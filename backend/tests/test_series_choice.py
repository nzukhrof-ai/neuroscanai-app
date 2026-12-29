"""Choosing the T1C and the T2 when an upload holds several series (D227): the list, the choice,
what is deleted, who may do it, and the limits. Made-up series only; the real sandboxed child."""

import io
import json
import re
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.rate_limit import RedisContext
from app.core.time import utcnow
from app.models import FileKind, MriSequence, Scan, ScanStatus, StoredFile, UploadFormat
from app.schemas.scans import SERIES_PROBLEMS, SERIES_WAIT_MINUTES
from app.services import series as series_service
from app.services.storage import FileStore
from app.worker import limits, sweep
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.archives import dicom_files_from_zip, gunzip_limited
from app.worker.parsing.dicom import volume_from_dicom
from app.worker.parsing.nifti import read_nifti
from app.worker.parsing.series import list_series
from app.worker.parsing.volume import Volume, canonical, canonical_grid
from app.worker.process import process_scan
from app.worker.protocol import ChildReport, SeriesInfo, decode, encode
from app.worker.sandbox import Outcome, SandboxResult, run_sandboxed
from tests import synthetic
from tests.conftest import ApiFactory
from tests.helpers import OCTET, audit_events
from tests.synthetic import IDENTIFYING, SECONDARY_CAPTURE, dicom_series, dicom_slice, series_zip
from tests.test_uploads_api import files_on_disk, queued_jobs, sign_in

MASTER = bytes(range(32))
KEY = bytes(32)
UID = "1.2.826.0.1.3680043.8.498.6"
OTHER_GRID = {"origin": (5.0, 5.0)}


def one(number: int, description: str | None, **changes: object) -> list[bytes]:
    """One series of the made-up examination; each has its own identifier and pixel values."""
    settings = {
        "series_uid": f"{UID}{number}",
        "description": description,
        "series_date": "20240301",
        "value_offset": 100 * number,
        **changes,
    }
    return dicom_series(5, **settings)


def examination() -> list[bytes]:
    return [
        *one(1, "Localizer", geometry=False),
        *one(2, "AX T1 POST"),
        *one(3, "AX T2 FSE"),
        *one(4, "SAG T2", **OTHER_GRID),
        *one(5, "Dose report", modality="CT"),
    ]


@pytest.fixture
def storage(tmp_path: Path) -> Path:
    return tmp_path / "storage"


@pytest.fixture
def store(storage: Path) -> FileStore:
    return FileStore(storage, MASTER)


@pytest.fixture
def client(make_api: ApiFactory, storage: Path) -> TestClient:
    return make_api(storage_dir=storage)


def upload(api: TestClient, files: list[bytes]) -> str:
    response = api.post("/scans/studies/examination", content=series_zip(files), headers=OCTET)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    return str(response.json()["scan_id"])


def upload_boxes(api: TestClient, t1c: bytes, t2: bytes) -> str:
    response = api.post("/scans/studies", content=t1c, headers=OCTET)
    assert response.status_code == 202, response.text
    scan_id = str(response.json()["scan_id"])
    second = api.put(f"/scans/{scan_id}/sequences/t2", content=t2, headers=OCTET)
    assert second.status_code == 202, second.text
    return scan_id


def work(db: Session, store: FileStore, scan_id: str) -> Scan:
    process_scan(db, store, uuid.UUID(scan_id))
    db.expire_all()
    scan = db.get(Scan, uuid.UUID(scan_id))
    assert scan is not None
    return scan


def stored(db: Session, kind: FileKind) -> list[StoredFile]:
    db.expire_all()
    return list(db.scalars(select(StoredFile).where(StoredFile.kind == kind)))


# ---------------------------------------------------------------- the whole way


def test_a_whole_examination_from_the_list_to_the_result(
    client: TestClient, db: Session, store: FileStore, redis: RedisContext, storage: Path
) -> None:
    sign_in(client, db)
    scan_id = upload(client, examination())
    scan = work(db, store, scan_id)
    assert scan.status is ScanStatus.CHOOSING_SERIES
    # The upload itself is gone; one raw file per usable series, and the list.
    assert sorted(f.series_number or 0 for f in stored(db, FileKind.QUARANTINE)) == [2, 3, 4]
    assert len(files_on_disk(storage)) == 4
    assert client.get("/scans", params={"status": "active"}).json()["total"] == 1

    body = client.get(f"/scans/{scan_id}/series").json()
    assert body["choose"] == ["t1c", "t2"]
    rows = [(s["number"], s["description"], s["modality"], s["images"]) for s in body["series"]]
    assert rows == [
        (1, "Localizer", "MR", 5),
        (2, "AX T1 POST", "MR", 5),
        (3, "AX T2 FSE", "MR", 5),
        (4, "SAG T2", "MR", 5),
        (5, "Dose report", "CT", 5),
    ]
    assert {s["date"] for s in body["series"]} == {"2024-03-01"}
    assert [s["roles"] for s in body["series"]] == [[], *[["t1c", "t2"]] * 3, []]
    assert [s["problem"] for s in body["series"]] == [
        SERIES_PROBLEMS[ErrorCode.IRREGULAR_SLICES],
        None,
        None,
        None,
        SERIES_PROBLEMS[ErrorCode.NOT_MRI],
    ]
    assert [s["has_preview"] for s in body["series"]] == [False, True, True, True, False]

    chosen = client.post(f"/scans/{scan_id}/series", json={"t1c": 2, "t2": 3})
    assert (chosen.status_code, chosen.json()["status"]) == (202, "queued")
    # The other series, their keys and the list are gone at once, before anything is analysed.
    kept = stored(db, FileKind.QUARANTINE)
    assert {f.sequence for f in kept} == {MriSequence.T1C, MriSequence.T2}
    assert {f.series_number for f in kept} == {None}
    assert stored(db, FileKind.SERIES_LIST) == []
    assert len(files_on_disk(storage)) == 2
    assert uuid.UUID(scan_id) in queued_jobs(redis)
    assert client.get(f"/scans/{scan_id}/series").status_code == 409

    scan = work(db, store, scan_id)
    assert (scan.status, scan.study_match_checked) == (ScanStatus.DONE, True)
    # What was stored is the chosen series, and only it.
    images = {f.sequence: f for f in stored(db, FileKind.IMAGE)}
    t1c = volume_from_dicom(one(2, "AX T1 POST"))
    voxels, _ = canonical(t1c)
    raw = gunzip_limited(store.read_all(images[MriSequence.T1C], max_bytes=10**7))
    assert np.array_equal(read_nifti(raw).data, voxels)
    assert [value for value in IDENTIFYING if value in raw] == []
    assert stored(db, FileKind.QUARANTINE) == []


def test_the_audit_log_holds_counts_only(client: TestClient, db: Session, store: FileStore) -> None:
    user = sign_in(client, db)
    scan_id = upload(client, examination())
    work(db, store, scan_id)
    client.post(f"/scans/{scan_id}/series", json={"t1c": 2, "t2": 3})
    [event] = [e for e in audit_events(db) if e.event_type == "scan.series_chosen"]
    assert event.actor_user_id == user.id
    assert event.details == {"scan_id": scan_id, "found": 5, "kept": 2, "deleted": 3}
    everything = json.dumps([e.details for e in audit_events(db)])
    assert "AX T" not in everything and "Localizer" not in everything


# ---------------------------------------------------------------- the two boxes


def test_only_the_file_with_several_series_is_asked_about(
    client: TestClient, db: Session, store: FileStore
) -> None:
    sign_in(client, db)
    t1c = series_zip([*one(2, "AX T1 POST"), *one(6, "AX T1 PRE")])
    scan_id = upload_boxes(client, t1c, series_zip(one(3, "AX T2 FSE")))
    assert work(db, store, scan_id).status is ScanStatus.CHOOSING_SERIES
    body = client.get(f"/scans/{scan_id}/series").json()
    assert body["choose"] == ["t1c"]
    assert [s["roles"] for s in body["series"]] == [["t1c"], ["t1c"]]
    for wrong in ({}, {"t2": 1}, {"t1c": 1, "t2": 2}, {"t1c": 9}):
        assert client.post(f"/scans/{scan_id}/series", json=wrong).status_code == 400
    assert client.post(f"/scans/{scan_id}/series", json={"t1c": 1}).status_code == 202
    assert work(db, store, scan_id).status is ScanStatus.DONE


def test_a_nifti_beside_several_series_is_compared_before_the_choice(
    client: TestClient, db: Session, store: FileStore
) -> None:
    """The NIfTI file has another grid than every series: refused, and nothing is deleted."""
    sign_in(client, db)
    t1c = series_zip([*one(2, "AX T1 POST"), *one(6, "AX T1 PRE")])
    scan_id = upload_boxes(client, t1c, synthetic.study_niftis()[1])
    assert work(db, store, scan_id).status is ScanStatus.CHOOSING_SERIES
    refused = client.post(f"/scans/{scan_id}/series", json={"t1c": 1})
    assert refused.status_code == 409 and "different grids" in refused.json()["detail"]
    assert len(stored(db, FileKind.QUARANTINE)) == 3


def test_several_series_in_both_boxes_are_numbered_together(
    client: TestClient, db: Session, store: FileStore
) -> None:
    sign_in(client, db)
    both = series_zip([*one(2, "AX T1 POST"), *one(3, "AX T2 FSE")])
    scan_id = upload_boxes(client, both, both)
    work(db, store, scan_id)
    body = client.get(f"/scans/{scan_id}/series").json()
    assert {s["number"]: s["roles"] for s in body["series"]} == {
        1: ["t1c"],
        2: ["t1c"],
        3: ["t2"],
        4: ["t2"],
    }
    same = client.post(f"/scans/{scan_id}/series", json={"t1c": 1, "t2": 3})
    assert same.status_code == 409 and "same series" in same.json()["detail"]
    assert client.post(f"/scans/{scan_id}/series", json={"t1c": 1, "t2": 4}).status_code == 202
    assert work(db, store, scan_id).status is ScanStatus.DONE


def test_one_series_per_file_is_never_asked_about(
    client: TestClient, db: Session, store: FileStore
) -> None:
    sign_in(client, db)
    scan_id = upload_boxes(
        client, series_zip(one(2, "AX T1 POST")), series_zip(one(3, "AX T2 FSE"))
    )
    assert work(db, store, scan_id).status is ScanStatus.DONE


# ---------------------------------------------------------------- refused choices


@pytest.mark.parametrize(
    ("choice", "code", "words"),
    [
        (
            {"t1c": 2, "t2": 4},
            409,
            "These two series are on different grids. "
            "Choose a T1C and T2 from the same examination.",
        ),
        ({"t1c": 2, "t2": 2}, 409, "same series"),
        ({"t1c": 2}, 400, "Choose one series"),
        ({"t1c": 2, "t2": 1}, 400, "Choose one series"),  # not usable
        ({"t1c": 2, "t2": 99}, 400, "Choose one series"),
        ({"t1c": 2, "t2": 3, "flair": 4}, 422, ""),
    ],
)
def test_a_refused_choice_deletes_nothing(
    client: TestClient,
    db: Session,
    store: FileStore,
    storage: Path,
    choice: dict[str, int],
    code: int,
    words: str,
) -> None:
    sign_in(client, db)
    scan_id = upload(client, examination())
    work(db, store, scan_id)
    before = files_on_disk(storage)
    refused = client.post(f"/scans/{scan_id}/series", json=choice)
    assert refused.status_code == code
    assert words in str(refused.json()["detail"])
    assert files_on_disk(storage) == before
    assert client.get(f"/scans/{scan_id}").json()["status"] == "choosing_series"
    assert client.post(f"/scans/{scan_id}/series", json={"t1c": 2, "t2": 3}).status_code == 202


def test_series_of_two_examinations_are_not_combined(
    client: TestClient, db: Session, store: FileStore
) -> None:
    sign_in(client, db)
    files = [*one(2, "AX T1 POST"), *one(3, "AX T2 FSE", study_uid=f"{UID}9")]
    scan_id = upload(client, files)
    work(db, store, scan_id)
    refused = client.post(f"/scans/{scan_id}/series", json={"t1c": 1, "t2": 2})
    assert refused.status_code == 409
    assert "different patients or examinations" in refused.json()["detail"]
    assert len(stored(db, FileKind.QUARANTINE)) == 2


@pytest.mark.parametrize("patients", [2, 60])  # 60: more than an upload may hold series
def test_a_zip_of_several_patients_is_refused(
    client: TestClient, db: Session, store: FileStore, storage: Path, patients: int
) -> None:  # D244
    sign_in(client, db)
    files = [f for n in range(patients) for f in one(n + 1, "AX T1", patient_id=f"SYN-{n}")]
    scan_id = upload(client, files)
    work(db, store, scan_id)
    body = client.get(f"/scans/{scan_id}").json()
    assert body["status"] == "rejected"
    assert body["error"] == "This zip holds several cases. Upload one case folder at a time."
    assert files_on_disk(storage) == []


def test_a_missing_patient_id_is_not_another_patient() -> None:
    files = [*one(2, "AX T1 POST"), *one(3, "AX T2 FSE", patient_id="")]
    assert len(list_series(UploadFormat.DICOM_ZIP, series_zip(files), KEY)[0]) == 2


@pytest.mark.parametrize(
    "files",
    [
        one(2, "AX T1 POST"),  # one series: no T2 to choose
        [*one(2, "AX T1 POST"), *one(5, "CT", modality="CT")],
        [*one(1, "a", modality="CT"), *one(5, "b", modality="CT")],
    ],
)
def test_an_examination_without_two_usable_series_is_refused(
    client: TestClient, db: Session, store: FileStore, storage: Path, files: list[bytes]
) -> None:
    sign_in(client, db)
    scan = work(db, store, upload(client, files))
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, ErrorCode.NO_USABLE_SERIES)
    assert files_on_disk(storage) == []


def test_only_a_zip_is_a_whole_examination(client: TestClient, db: Session) -> None:
    sign_in(client, db)
    for body in (synthetic.study_niftis()[0], synthetic.png(), dicom_slice()):
        refused = client.post("/scans/studies/examination", content=body, headers=OCTET)
        assert refused.status_code == 415


# ---------------------------------------------------------------- owner only, waiting, deleting


def test_only_the_owner_sees_the_list_and_chooses(
    make_api: ApiFactory, db: Session, store: FileStore, storage: Path
) -> None:
    owner = make_api(storage_dir=storage)
    sign_in(owner, db)
    scan_id = upload(owner, examination())
    work(db, store, scan_id)
    other = make_api(storage_dir=storage)
    sign_in(other, db, "other@example.com")
    paths = (f"/scans/{scan_id}/series", f"/scans/{scan_id}/series/2/preview")
    assert [other.get(path).status_code for path in paths] == [404, 404]
    assert other.post(paths[0], json={"t1c": 2, "t2": 3}).status_code == 404
    outsider = make_api(storage_dir=storage)
    assert [outsider.get(path).status_code for path in paths] == [401, 401]
    assert len(stored(db, FileKind.QUARANTINE)) == 3


def test_without_a_choice_everything_is_deleted_after_45_minutes(
    client: TestClient, db: Session, store: FileStore, redis: RedisContext, storage: Path
) -> None:
    assert timedelta(minutes=SERIES_WAIT_MINUTES) == sweep.SERIES_WAIT < sweep.QUARANTINE_MAX_AGE
    sign_in(client, db)
    scan_id = upload(client, examination())
    scan = work(db, store, scan_id)
    for minutes, given_up in ((44, 0), (46, 1)):
        scan.created_at = utcnow() - timedelta(minutes=minutes)
        db.commit()
        assert sweep.sweep(db, store, redis).series_not_chosen == given_up
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.SERIES_NOT_CHOSEN)
    assert files_on_disk(storage) == [] and db.scalars(select(StoredFile)).all() == []
    late = client.post(f"/scans/{scan_id}/series", json={"t1c": 2, "t2": 3})
    assert late.status_code == 409


def test_a_waiting_study_can_be_deleted_with_all_its_series(
    client: TestClient, db: Session, store: FileStore, storage: Path
) -> None:
    sign_in(client, db)
    scan_id = upload(client, examination())
    work(db, store, scan_id)
    assert client.delete(f"/scans/{scan_id}").status_code == 204
    assert files_on_disk(storage) == []


def test_raw_series_and_the_list_are_encrypted_and_never_served(
    client: TestClient, db: Session, store: FileStore, storage: Path
) -> None:
    sign_in(client, db)
    scan_id = upload(client, examination())
    work(db, store, scan_id)
    for path in files_on_disk(storage):
        content = path.read_bytes()
        assert b"DICM" not in content and b"AX T1" not in content
    assert client.get(f"/scans/{scan_id}/image").status_code == 404


# ---------------------------------------------------------------- nothing names the patient


@pytest.mark.parametrize(
    "description",
    [
        "T1 SYNTHETIC PATIENT",
        "t1 synthetic",
        "SYNTHETICPATIENT_T1",
        "SYN-ID-4711 T1",
        "T1 SYNID4711",
        "T1 1970-01-01",
        "T1 ACC-98765",
    ],
)
def test_a_description_that_names_the_patient_is_left_out(description: str) -> None:
    data = series_zip([*one(2, description), *one(3, "AX T2 FSE")])
    series, _ = list_series(UploadFormat.DICOM_ZIP, data, KEY)
    assert [s.description for s in series] == [None, "AX T2 FSE"]


def test_one_file_that_names_the_patient_is_enough() -> None:
    mixed = [*one(2, "AX T1")[:4], one(2, "AX T1 SYNTHETIC")[4]]
    series, _ = list_series(UploadFormat.DICOM_ZIP, series_zip([*mixed, *one(3, "T2")]), KEY)
    assert series[0].description is None


def test_nothing_identifying_leaves_the_child_except_in_the_raw_files() -> None:
    series, files = list_series(UploadFormat.DICOM_ZIP, series_zip(examination()), KEY)
    said = encode(ChildReport(ok=True, series=tuple(series)), {})
    pictures = b"".join(bytes(f) for name, f in files.items() if name.startswith("preview_"))
    for value in [*IDENTIFYING, UID.encode()]:
        assert value not in said and value not in pictures
    # The keys that compare two series change with every upload.
    again, _ = list_series(UploadFormat.DICOM_ZIP, series_zip(examination()), b"\x01" * 32)
    assert series[1].patient_key != again[1].patient_key


def test_the_preview_is_a_small_png_of_the_middle_slice_without_text(
    client: TestClient, db: Session, store: FileStore
) -> None:
    ramp = np.tile(np.arange(400, dtype=np.uint16), (300, 1))
    files = [
        dicom_slice(
            index=i,
            rows=300,
            columns=400,
            series_uid=f"{UID}2",
            pixels=ramp if i == 2 else ramp * 0,
        )
        for i in range(5)
    ]
    sign_in(client, db)
    # Not compressed, as the browser sends it. The empty slices would look like a zip bomb if they
    # were compressed on the way.
    entries = [(f"{i}.dcm", f) for i, f in enumerate([*files, *one(3, "AX T2 FSE")])]
    zipped = synthetic.zip_of(entries, compression=zipfile.ZIP_STORED)
    response = client.post("/scans/studies/examination", content=zipped, headers=OCTET)
    scan_id = response.json()["scan_id"]
    work(db, store, scan_id)
    _, content = list_series(UploadFormat.DICOM_ZIP, zipped, KEY)
    assert len(dicom_files_from_zip(bytes(content["series_1"]))) == 5
    response = client.get(f"/scans/{scan_id}/series/1/preview")
    assert response.headers["content-type"] == "image/png"
    assert "no-store" in response.headers["cache-control"]
    picture = Image.open(io.BytesIO(response.content))
    assert picture.size == (160, 120) and picture.mode == "L"
    assert picture.info == {}
    pixels = np.asarray(picture)
    assert pixels[60, 0] < 10 and pixels[60, 159] > 245  # the ramp, so the middle one of the five
    assert client.get(f"/scans/{scan_id}/series/9/preview").status_code == 404


@pytest.mark.parametrize(
    "changes",
    [
        {"burned_in": "YES"},
        {"sop_class": SECONDARY_CAPTURE},
        {"image_type": ("DERIVED", "SECONDARY", "SCREEN SAVE")},
    ],
)
def test_a_series_with_burned_in_text_gets_no_preview(changes: dict[str, object]) -> None:
    data = series_zip([*one(2, "AX T1", **changes), *one(3, "AX T2")])
    _, files = list_series(UploadFormat.DICOM_ZIP, data, KEY)
    assert set(files) == {"series_1", "series_2", "preview_2"}


# ---------------------------------------------------------------- limits and hostile input


def test_each_series_gets_exactly_its_own_files() -> None:
    first, second = one(2, "a"), one(3, "b")
    mixed = [f for pair in zip(first, second, strict=True) for f in pair]
    _, files = list_series(UploadFormat.DICOM_ZIP, series_zip(mixed), KEY)
    for name, expected in (("series_1", first), ("series_2", second)):
        with zipfile.ZipFile(io.BytesIO(bytes(files[name]))) as archive:
            assert [archive.read(n) for n in archive.namelist()] == expected


def test_the_limits_of_a_zip_still_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    files = examination()

    def refusal(data: bytes) -> ErrorCode:
        with pytest.raises(ParseError) as refused:
            list_series(UploadFormat.DICOM_ZIP, data, KEY)
        return refused.value.code

    good = series_zip(files)
    entries = [(f"{i}.dcm", f) for i, f in enumerate(files)]
    unsafe = synthetic.zip_of([*entries, ("../x.dcm", files[0])])
    assert refusal(unsafe) is ErrorCode.ARCHIVE_PATHS
    assert refusal(synthetic.zip_of([*entries, ("n.zip", good)])) is ErrorCode.ARCHIVE_NESTED
    bomb = synthetic.zip_of([*entries, ("zeros.bin", bytes(5_000_000))])
    assert refusal(bomb) is ErrorCode.ARCHIVE_COMPRESSION
    with monkeypatch.context() as patch:
        patch.setattr(limits, "MAX_ZIP_ENTRIES", len(files) - 1)
        assert refusal(good) is ErrorCode.ARCHIVE_TOO_LARGE
    with monkeypatch.context() as patch:
        patch.setattr(limits, "MAX_UNPACKED_BYTES", sum(map(len, files)) - 1)
        assert refusal(good) is ErrorCode.ARCHIVE_TOO_LARGE
    with monkeypatch.context() as patch:
        patch.setattr(limits, "MAX_SERIES", 4)
        assert refusal(good) is ErrorCode.TOO_MANY_SERIES


def test_a_series_over_the_volume_limit_cannot_be_chosen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_VOLUME_VOXELS", 200)  # 5 slices of 30 voxels fit, 8 do not
    big = dicom_series(8, series_uid=f"{UID}7")
    series, files = list_series(
        UploadFormat.DICOM_ZIP, series_zip([*one(2, "a"), *big, *one(3, "b")]), KEY
    )
    assert [s.problem for s in series] == [None, ErrorCode.VOLUME_TOO_LARGE, None]
    assert "series_2" not in files


def test_a_series_with_broken_pixels_is_listed_but_cannot_be_chosen() -> None:
    broken = dicom_series(5, series_uid=f"{UID}8", compressed=True)
    data = series_zip([*one(2, "a"), *broken, *one(3, "b")])
    series, files = list_series(UploadFormat.DICOM_ZIP, data, KEY)
    assert series[1].problem is ErrorCode.COMPRESSED_UNREADABLE
    assert not {"series_2", "preview_2"} & set(files)


def test_the_largest_list_fits_the_childs_report() -> None:
    files = [
        dicom_slice(index=i, series_uid=f"{UID}{n}", description="\u0639" * 64)
        for n in range(100, 100 + limits.MAX_SERIES)
        for i in range(2)
    ]
    series, content = list_series(UploadFormat.DICOM_ZIP, series_zip(files), KEY)
    report = ChildReport(ok=True, series=tuple(series))
    decoded, _ = decode(encode(report, {name: bytes(f) for name, f in content.items()}))
    assert decoded.series is not None and len(decoded.series) == limits.MAX_SERIES


INFO = SeriesInfo(number=1, images=5)
TWO = (INFO, INFO.model_copy(update={"number": 2}))
RAW = {"series_1": b"a", "series_2": b"b"}


@pytest.mark.parametrize(
    ("series", "files"),
    [
        (None, {}),
        (TWO, {}),  # says two, sends none
        ((INFO, INFO), RAW),
        ((INFO,), {"series_1": b"a"}),
        (TWO, {**RAW, "preview_1": b"<script>"}),
        (TWO, {**RAW, "preview_3": b"\x89PNG\r\n\x1a\n"}),
        (TWO, {**RAW, "image": b"x"}),
    ],
)
def test_a_malformed_answer_about_the_series_is_not_trusted(
    client: TestClient,
    db: Session,
    store: FileStore,
    series: tuple[SeriesInfo, ...] | None,
    files: dict[str, bytes],
) -> None:
    sign_in(client, db)
    scan_id = upload(client, examination())
    answer = encode(ChildReport(ok=True, series=series), files)
    process_scan(
        db,
        store,
        uuid.UUID(scan_id),
        sandbox=lambda *_, **__: SandboxResult(Outcome.FINISHED, answer),
    )
    db.expire_all()
    scan = db.get(Scan, uuid.UUID(scan_id))
    assert scan is not None and scan.error_code == ErrorCode.WORKER_FAILED
    assert db.scalars(select(StoredFile)).all() == []


def test_a_scan_deleted_while_its_series_are_read_leaves_nothing(
    client: TestClient, db: Session, store: FileStore, storage: Path
) -> None:
    sign_in(client, db)
    scan_id = upload(client, examination())

    def sandbox(module: str, args: list[str], stdin: bytes, **limit: float) -> SandboxResult:
        result = run_sandboxed(module, args, stdin, **limit)  # type: ignore[arg-type]
        assert client.delete(f"/scans/{scan_id}").status_code == 204
        return result

    process_scan(db, store, uuid.UUID(scan_id), sandbox=sandbox)
    assert files_on_disk(storage) == [] and db.scalars(select(StoredFile)).all() == []


# ---------------------------------------------------------------- parts


@pytest.mark.parametrize(
    "native",
    [
        np.diag([1.1, 0.9, 2.0, 1.0]),
        np.diag([-1.1, -0.9, 2.0, 1.0]),
        np.array([[0, 0, 2.0, 5], [-1.1, 0, 0, 6], [0, 0.9, 0, 7], [0, 0, 0, 1.0]]),
    ],
)
def test_the_grid_from_the_header_is_the_grid_of_the_voxels(
    native: np.typing.NDArray[np.float64],
) -> None:
    volume = Volume(data=np.zeros((4, 5, 6), dtype=np.float32), affine=native)
    voxels, affine = canonical(volume)
    shape, grid = canonical_grid((4, 5, 6), native)
    assert shape == voxels.shape and np.allclose(grid, affine)


def test_the_list_survives_being_stored() -> None:
    offered = series_service.OfferedSeries(INFO, (MriSequence.T1C,), b"\x89PNG\r\n\x1a\nx")
    listed = series_service.SeriesList([offered], series_service.SettledFile(TWO[1]))
    assert series_service.SeriesList.from_json(listed.to_json()) == listed


def test_every_reason_is_said_in_words() -> None:
    assert all(re.fullmatch(r"[A-Z][^.!]+", text) for text in SERIES_PROBLEMS.values())
