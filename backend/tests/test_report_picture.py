"""The picture of the scan in the PDF of a report, from the encrypted files to the PDF (D259)."""

import logging
from io import BytesIO
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pypdf import PdfReader
from sqlalchemy.orm import Session

from app.inference.contract import FactsCard, TumorLabel
from app.inference.real2d.canonical import canonicalise
from app.models import FileKind, InputType, MriSequence, Scan, User
from app.reports.picture import CORE_COLOUR, EDEMA_COLOUR
from app.services.storage import FileStore
from app.worker.parsing.volume import nifti_gz
from tests.conftest import ApiFactory
from tests.test_reports import card, sound_card, suspected_card
from tests.test_reports_api import MASTER, ask_and_write, finished_scan, sign_in

Pixels = npt.NDArray[np.uint8]


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def client(make_api: ApiFactory, store: FileStore) -> TestClient:
    return make_api(storage_dir=store.root)


@pytest.fixture
def user(client: TestClient, db: Session) -> User:
    return sign_in(client, db)


def png(pixels: Pixels) -> bytes:
    out = BytesIO()
    Image.fromarray(pixels).save(out, "PNG")
    return out.getvalue()


def scan_with(
    db: Session,
    store: FileStore,
    user: User,
    facts: FactsCard,
    mask: Pixels,
    files: dict[FileKind, bytes],
) -> Scan:
    affine = np.eye(4)
    scan = finished_scan(
        db, store, user, facts, mask=nifti_gz(mask, affine, orientation_known=True)
    )
    for kind, content in files.items():
        sequence = MriSequence.T1C if kind is FileKind.IMAGE else None
        with store.create(
            db, owner_id=user.id, scan_id=scan.id, kind=kind, sequence=sequence
        ) as writer:
            writer.write(content)
    db.commit()
    return scan


def pdf_of(client: TestClient, db: Session, store: FileStore, scan: Scan) -> PdfReader:
    ask_and_write(client, db, store, scan)
    files = sorted(store.root.parent.rglob("*"))
    response = client.get(f"/scans/{scan.id}/report/pdf")
    assert response.status_code == 200
    assert sorted(store.root.parent.rglob("*")) == files  # nothing is written
    return PdfReader(BytesIO(response.content))


def the_picture(reader: PdfReader, caption: str = "AI tumor outline") -> Pixels:
    [found] = [image for page in reader.pages for image in page.images]
    text = " ".join(" ".join(page.extract_text().split()) for page in reader.pages)
    assert len(list(reader.pages[0].images)) == 1
    assert caption in text
    assert found.image is not None
    return np.asarray(found.image.convert("RGB"))


def middle_of(picture: Pixels, colour: tuple[int, int, int]) -> tuple[float, float]:
    """Row and column of the middle of a line, as shares of the picture."""
    places = np.argwhere((picture == colour).all(axis=2))
    assert len(places) > 0
    row, column = (places.min(axis=0) + places.max(axis=0)) / 2 / np.array(picture.shape[:2])
    return float(row), float(column)


def test_a_2d_report_shows_the_picture_with_the_outline(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    # A small head away from the middle, with text beside it, so the conversion moves everything.
    image = Image.new("L", (500, 400))
    drawing = ImageDraw.Draw(image)
    drawing.ellipse((40, 60, 200, 260), fill=120)
    drawing.ellipse((90, 90, 120, 120), fill=250)  # the tumor
    drawing.text((350, 350), "SOME TEXT", fill=255)
    pixels = np.asarray(image, dtype=np.uint8)
    seen = canonicalise(pixels)
    assert seen.changed and seen.report["moved"]
    mask = np.zeros((*pixels.shape, 1), dtype=np.uint8)
    mask[90:121, 90:121] = 1

    files = {FileKind.IMAGE: png(pixels), FileKind.CANONICAL: png(seen.picture)}
    scan = scan_with(db, store, user, card(input_type=InputType.IMAGE_2D), mask, files)
    picture = the_picture(pdf_of(client, db, store, scan))

    tumor = np.argwhere(seen.picture > 200)
    expected = (tumor.min(axis=0) + tumor.max(axis=0)) / 2 / np.array(seen.picture.shape)
    assert middle_of(picture, CORE_COLOUR) == pytest.approx(tuple(expected), abs=0.01)


def test_a_3d_report_shows_the_slice_with_the_largest_outline(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    shape = (60, 80, 20)
    voxels = np.zeros(shape, dtype=np.float32)
    voxels[5:55, 5:75, :] = 100
    voxels[5:55, 5:75, 12] = 50
    voxels[0, 0, 12] = 400  # only this slice has a bright corner: right, back
    mask = np.zeros(shape, dtype=np.uint8)
    mask[10:14, 60:64, 5:15] = 1
    mask[8:20, 56:70, 12] = 2  # the largest area
    mask[10:14, 60:64, 12] = 1

    files = {FileKind.IMAGE: nifti_gz(voxels, np.eye(4), orientation_known=True)}
    scan = scan_with(db, store, user, sound_card(), mask, files)
    picture = the_picture(pdf_of(client, db, store, scan))

    # x runs to the patient's right, which is on the left of the picture; the front is at the top.
    assert picture.shape[0] / picture.shape[1] == pytest.approx(80 / 60, abs=0.01)
    assert middle_of(picture, EDEMA_COLOUR) == pytest.approx((1 - 63 / 80, 1 - 14 / 60), abs=0.01)
    assert middle_of(picture, CORE_COLOUR) == pytest.approx((1 - 62 / 80, 1 - 12 / 60), abs=0.01)
    assert picture[-3, -3].min() > 200  # the corner of slice 12


def test_without_a_picture_the_pdf_is_still_made(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mask = np.zeros((60, 80, 20), dtype=np.uint8)
    mask[10:14, 60:64, 5:15] = 1
    files = {FileKind.IMAGE: b"this is no scan"}
    scan = scan_with(db, store, user, sound_card(), mask, files)
    with caplog.at_level(logging.WARNING, logger="app.reports.picture"):
        reader = pdf_of(client, db, store, scan)
    assert all(list(page.images) == [] for page in reader.pages)
    text = " ".join(" ".join(page.extract_text().split()) for page in reader.pages)
    assert "Impression" in text and "AI tumor outline" not in text
    assert "the PDF has no picture" in caplog.text


@pytest.mark.parametrize(
    ("facts", "caption"),
    [
        (card(input_type=InputType.IMAGE_2D, label=TumorLabel.NO_TUMOR), "No tumor outline"),
        (suspected_card(), "Outline not available"),
    ],
)
def test_unoutlined_scan_is_shown_without_coloured_pixels(
    client: TestClient, db: Session, store: FileStore, user: User, facts: FactsCard, caption: str
) -> None:
    image = np.full((120, 200), 90, dtype=np.uint8)
    scan = scan_with(db, store, user, facts, image, {FileKind.IMAGE: png(image)})
    picture = the_picture(pdf_of(client, db, store, scan), caption)
    assert np.all(picture == 90)
