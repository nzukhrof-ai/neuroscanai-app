"""The profile photo (D248): what is accepted, what is left of it, who gets it, and that it goes.
Made-up pictures only; the real child process."""

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.account import NO_PHOTO, PHOTO_DAMAGED, PHOTO_TOO_LARGE, PHOTO_TYPE, PHOTO_UNREADABLE
from app.core.rate_limit import Limit
from app.models import ProfilePhotoRecord, User
from app.services import profile_photo
from app.worker.photo_child import PHOTO_SIDE, clean_photo
from tests.conftest import ApiFactory
from tests.helpers import OCTET, PASSWORD, add_user, audit_events

URL = "/auth/me/photo"
SECRET = "GPS 31.5 N 74.3 E"
ORIENTATION = 0x0112


def picture(
    size: tuple[int, int] = (640, 480),
    *,
    kind: str = "JPEG",
    color: tuple[int, ...] = (200, 40, 40),
    orientation: int | None = None,
) -> bytes:
    image = Image.new("RGBA" if len(color) == 4 else "RGB", size, color)
    out = io.BytesIO()
    if kind == "PNG":
        info = PngInfo()
        info.add_text("Comment", SECRET)
        image.save(out, format="PNG", pnginfo=info)
    else:
        exif = Image.Exif()
        exif[0x010E] = SECRET  # ImageDescription
        if orientation:
            exif[ORIENTATION] = orientation
        image.save(out, format="JPEG", exif=exif, comment=SECRET.encode())
    return out.getvalue()


@pytest.fixture
def client(make_api: ApiFactory) -> TestClient:
    return make_api()


@pytest.fixture
def user(client: TestClient, db: Session) -> User:
    owner = add_user(db)
    login = client.post("/auth/login", json={"email": owner.email, "password": PASSWORD})
    assert login.status_code == 200 and login.json()["photo_changed_at"] is None
    return owner


def put(api: TestClient, data: bytes):  # type: ignore[no-untyped-def]
    return api.put(URL, content=data, headers=OCTET)


def photo_events(db: Session) -> list[tuple[str, dict[str, object]]]:
    db.expire_all()
    found = [e for e in audit_events(db) if e.event_type.startswith("account.photo")]
    return [(e.event_type, dict(e.details)) for e in found]


@pytest.mark.parametrize("kind", ["PNG", "JPEG"])
def test_a_photo_is_a_new_square_picture_without_anything_hidden(
    client: TestClient, user: User, kind: str
) -> None:
    upload = picture((900, 700), kind=kind) + b"<script>hidden after the picture</script>"
    assert SECRET.encode() in upload
    saved = put(client, upload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["photo_changed_at"] is not None
    assert client.get("/auth/me").json() == saved.json()

    answer = client.get(URL)
    assert answer.headers["content-type"] == "image/jpeg"
    assert answer.headers["cache-control"] == "no-store"
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert SECRET.encode() not in answer.content and b"script" not in answer.content
    shown = Image.open(io.BytesIO(answer.content))
    assert (shown.format, shown.mode, shown.size) == ("JPEG", "RGB", (PHOTO_SIDE, PHOTO_SIDE))
    assert len(shown.getexif()) == 0 and "comment" not in shown.info
    red, green, blue = shown.getpixel((256, 256))  # type: ignore[misc]
    assert red > 180 and green < 60 and blue < 60  # still in colour


def test_it_is_upright_cut_from_the_middle_and_never_made_larger() -> None:
    wide = Image.new("RGB", (300, 100), "white")
    wide.paste((0, 0, 255), (100, 0, 200, 100))  # the middle
    out = io.BytesIO()
    wide.save(out, format="PNG")
    cut = Image.open(io.BytesIO(clean_photo(out.getvalue(), expected_format="PNG")))
    assert cut.size == (100, 100)
    assert cut.getpixel((5, 5))[2] > 200 and cut.getpixel((5, 5))[0] < 60  # type: ignore[index]

    half = Image.new("RGB", (100, 100), "white")
    half.paste("black", (0, 0, 100, 50))  # black above
    exif = Image.Exif()
    exif[ORIENTATION] = 3  # taken upside down
    out = io.BytesIO()
    half.save(out, format="JPEG", exif=exif)
    turned = Image.open(io.BytesIO(clean_photo(out.getvalue(), expected_format="JPEG")))
    assert turned.convert("L").getpixel((50, 90)) < 60  # type: ignore[operator]


def test_a_see_through_picture_is_put_on_white() -> None:
    clear = picture((50, 50), kind="PNG", color=(0, 0, 0, 0))
    shown = Image.open(io.BytesIO(clean_photo(clear, expected_format="PNG")))
    assert min(shown.getpixel((25, 25))) > 250  # type: ignore[arg-type]


def test_what_is_refused(client: TestClient, db: Session, user: User) -> None:
    def refused(data: bytes) -> tuple[int, str]:
        answer = put(client, data)
        return answer.status_code, answer.json()["detail"]

    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, format="GIF")
    for other in (b"", b"plain text", gif.getvalue(), b"<svg onload='alert(1)'/>", b"%PDF-1.7"):
        assert refused(other) == (415, PHOTO_TYPE)
    assert refused(b"\xff\xd8\xff" + bytes(5 * 1024 * 1024)) == (413, PHOTO_TOO_LARGE)
    assert refused(b"\xff\xd8\xff" + bytes(100)) == (422, PHOTO_UNREADABLE)
    assert refused(picture()[:900]) == (422, PHOTO_UNREADABLE)
    many = put(client, picture((8200, 10), kind="PNG"))
    assert many.status_code == 422 and "too many pixels" in many.json()["detail"]
    form = client.put(URL, content=picture(), headers={"Content-Type": "image/jpeg"})
    assert form.status_code == 415
    assert db.scalars(select(ProfilePhotoRecord)).all() == [] and photo_events(db) == []


def test_only_its_owner_gets_it(client: TestClient, db: Session, user: User) -> None:
    assert put(client, picture()).status_code == 200
    client.post("/auth/logout")
    for answer in (client.get(URL), put(client, picture()), client.delete(URL)):
        assert answer.status_code == 401
    add_user(db, "other@example.com")
    login = {"email": "other@example.com", "password": PASSWORD}
    assert client.post("/auth/login", json=login).json()["photo_changed_at"] is None
    assert (client.get(URL).status_code, client.get(URL).json()["detail"]) == (404, NO_PHOTO)
    assert client.delete(URL).status_code == 200
    assert db.scalars(select(ProfilePhotoRecord.user_id)).all() == [user.id]


def test_it_is_encrypted_and_bound_to_its_user(client: TestClient, db: Session, user: User) -> None:
    put(client, picture())
    row = db.execute(text("SELECT * FROM profile_photos")).mappings().one()
    assert all(b"JFIF" not in bytes(v) for v in row.values() if isinstance(v, bytes | memoryview))
    # Copied to another account, or changed on disk, it does not open.
    other = add_user(db, "other@example.com")
    db.execute(text("UPDATE profile_photos SET user_id = :other"), {"other": other.id})
    db.commit()
    client.post("/auth/logout")
    client.post("/auth/login", json={"email": other.email, "password": PASSWORD})
    answer = client.get(URL)
    assert (answer.status_code, answer.json()["detail"]) == (500, PHOTO_DAMAGED)
    assert client.delete(URL).status_code == 200 and client.get(URL).status_code == 404


def test_changing_and_removing_are_audited_without_the_picture(
    client: TestClient, db: Session, user: User
) -> None:
    first = put(client, picture()).json()["photo_changed_at"]
    second = put(client, picture(color=(0, 0, 200))).json()["photo_changed_at"]
    assert second > first
    assert client.delete(URL).json()["photo_changed_at"] is None
    assert client.delete(URL).status_code == 200  # nothing left to remove
    assert client.get(URL).status_code == 404
    names = ["account.photo_added", "account.photo_changed", "account.photo_removed"]
    assert photo_events(db) == [(name, {}) for name in names]
    assert db.scalars(select(ProfilePhotoRecord)).all() == []


def test_the_export_has_it(client: TestClient, db: Session, user: User) -> None:
    def export() -> zipfile.ZipFile:
        answer = client.post("/auth/me/export", json={"password": PASSWORD})
        return zipfile.ZipFile(io.BytesIO(answer.content))

    assert "photo.jpg" not in export().namelist()
    put(client, picture())
    assert export().read("photo.jpg") == client.get(URL).content
    db.execute(text("UPDATE profile_photos SET sealed = 'damaged'"))
    db.commit()
    damaged = export()
    assert "photo.jpg" not in damaged.namelist()
    assert json.loads(damaged.read("account.json"))["photo_could_not_be_read"] is True


def test_the_number_of_changes_is_limited(
    client: TestClient, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profile_photo, "CHANGES_PER_USER", Limit("t-photo", 1, 60))
    assert put(client, b"no picture").status_code == 415
    assert put(client, picture()).status_code == 429
