"""SECURITY.md across the whole API (M8, docs/security_review.md).

These tests read the list of routes from the app itself, so a route added later is covered too: it
fails here until it is signed-in only, hides other users' scans, and is closed to non-admins.
"""

import logging
import re
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.body_limit import MAX_BODY_BYTES
from app.api.scans import SCAN_NOT_FOUND
from app.core.access_log import WithoutQuery, hide_queries
from app.core.config import Settings
from app.main import create_app
from app.models import AuditLog, Scan, User, UserRole
from app.services.storage import FileStore
from tests.conftest import ApiFactory, Outbox
from tests.helpers import PASSWORD, add_user, turn_on_2fa
from tests.test_scan_files_api import MASTER, finished_scan, scan_3d

# Everything a signed-out visitor may call. Each needs a reason.
PUBLIC = {
    ("GET", "/health"),
    ("GET", "/auth/csrf"),
    ("POST", "/auth/register"),
    ("POST", "/auth/verify-email"),
    ("POST", "/auth/resend-verification"),
    ("POST", "/auth/login"),
    ("POST", "/auth/login/2fa"),  # needs the cookie of the password step
    ("POST", "/auth/refresh"),  # needs the refresh cookie
    ("POST", "/auth/logout"),  # harmless when signed out
    ("POST", "/auth/password-reset/request"),
    ("POST", "/auth/password-reset/confirm"),
    ("GET", "/auth/google/start"),
    ("GET", "/auth/google/callback"),
    ("GET", "/auth/google/pending"),
    ("POST", "/auth/google/link"),
    ("POST", "/auth/google/sign-up"),
}


def _routes() -> list[tuple[str, str]]:
    from tests.conftest import TEST_ENV

    app = create_app(Settings(_env_file=None, **TEST_ENV))  # type: ignore[arg-type]
    return sorted(
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    )


ROUTES = _routes()
OF_A_SCAN = [(method, path) for method, path in ROUTES if "{scan_id}" in path]
ADMIN = [(method, path) for method, path in ROUTES if path.startswith("/auth/admin")]


def filled(path: str, scan_id: object = None) -> str:
    values = {"scan_id": str(scan_id or uuid.uuid4()), "sequence": "t2", "number": "1"}
    return re.sub(r"\{(\w+)(:\w+)?\}", lambda m: values.get(m[1], str(uuid.uuid4())), path)


# A valid body where the route needs one, so that the refusal is about the scan, not the body.
BODIES: dict[str, dict[str, object]] = {
    "/scans/{scan_id}/patient-details": {"name": "Test Patient 001", "patient_id": "TEST-0001"},
    "/scans/{scan_id}/report/edits": {
        "section": "findings",
        "index": 0,
        "text": "A tumor is seen.",
        "version": "x",
        "confirm": True,
    },
    "/scans/{scan_id}/report/approval": {"name": "Dr. Example", "version": "x", "confirm": True},
    "/scans/{scan_id}/report/approval/went-back": {"version": "x"},
    "/scans/{scan_id}/series": {"t1c": 1, "t2": 2},
}


def call(api: TestClient, method: str, path: str, scan_id: object = None) -> tuple[int, str]:
    url = filled(path, scan_id)
    if "/sequences/" in path and method == "PUT":
        octets = {"Content-Type": "application/octet-stream"}
        answer = api.request(method, url, content=b"x", headers=octets)
    elif method in ("GET", "DELETE"):
        answer = api.request(method, url)
    else:
        answer = api.request(method, url, json=BODIES.get(path, {}))
    return answer.status_code, answer.text


def sign_in(api: TestClient, user: User) -> None:
    body = {"email": user.email, "password": PASSWORD}
    assert api.post("/auth/login", json=body).status_code == 200


def test_the_lists_are_complete() -> None:
    """Read from the API description, which must not leave a route out."""
    hidden = "include_in_" + "schema"
    for file in Path("app").rglob("*.py"):
        assert hidden not in file.read_text("utf-8"), file
    assert len(ROUTES) > 50 and len(OF_A_SCAN) >= 15 and len(ADMIN) >= 5
    assert set(ROUTES) >= PUBLIC


# ------------------------------------------------------------------ who may (section 5)


@pytest.mark.parametrize(("method", "path"), [r for r in ROUTES if r not in PUBLIC])
def test_everything_else_needs_a_session(api: TestClient, method: str, path: str) -> None:
    assert call(api, method, path)[0] == 401


@pytest.mark.parametrize("role", [UserRole.CLINICIAN, UserRole.RESEARCHER])
@pytest.mark.parametrize(("method", "path"), ADMIN)
def test_admin_routes_refuse_everybody_else(
    api: TestClient, db: Session, method: str, path: str, role: UserRole
) -> None:
    sign_in(api, add_user(db, role=role))
    if path.endswith("/role"):
        body = {"password": PASSWORD, "code": "000000", "role": "researcher"}
        assert api.post(filled(path), json=body).status_code == 403
    elif path.endswith("/reset-2fa"):
        body = {"password": PASSWORD, "code": "000000"}
        assert api.post(filled(path), json=body).status_code == 403
    else:
        assert call(api, method, path)[0] == 403


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.mark.parametrize(("method", "path"), OF_A_SCAN)
def test_another_users_scan_looks_missing_on_every_route(
    make_api: ApiFactory, db: Session, store: FileStore, method: str, path: str
) -> None:
    """Two accounts. The second knows the id of the first one's scan and gets exactly the answer
    for an id that does not exist; the scan stays as it is."""
    api = make_api(storage_dir=store.root)
    owner = add_user(db, "owner@example.com")
    for scan in (scan_3d(db, store, owner), finished_scan(db, store, owner)):
        api.cookies.clear()
        api.headers["X-CSRF-Token"] = api.get("/auth/csrf").json()["csrf_token"]
        other = db.scalar(select(User).where(User.email == "other@example.com"))
        sign_in(api, other or add_user(db, "other@example.com"))
        theirs = call(api, method, path, scan.id)
        missing = call(api, method, path)
        assert theirs == missing
        assert theirs[0] == 404, theirs
        db.expire_all()
        assert db.scalar(select(func.count()).select_from(Scan).where(Scan.id == scan.id)) == 1


def test_another_users_scan_is_in_no_list_of_mine(
    make_api: ApiFactory, db: Session, store: FileStore
) -> None:
    api = make_api(storage_dir=store.root)
    scan = finished_scan(db, store, add_user(db, "owner@example.com"))
    sign_in(api, add_user(db, "other@example.com"))
    assert api.get(f"/scans/{scan.id}").json() == {"detail": SCAN_NOT_FOUND}
    since = {"since": "2020-01-01T00:00:00+00:00"}
    for path in ("/scans", "/scans/summary", "/scans/dashboard"):
        answer = api.get(path, params=since if path.endswith("summary") else None)
        assert answer.status_code == 200, answer.text
        assert str(scan.id) not in answer.text


# ------------------------------------------------------------------ input (sections 6 and 10)


@pytest.mark.parametrize(
    "text",
    ["' OR 1=1 --", "'; DROP TABLE users; --", "%' UNION SELECT password_hash FROM users --"],
)
def test_sql_in_a_field_is_only_text(api: TestClient, db: Session, text: str) -> None:
    user = add_user(db)
    for email in (f"{text}@example.com", text):
        answer = api.post("/auth/login", json={"email": email, "password": text})
        assert answer.status_code in (401, 422)
    sign_in(api, user)
    assert api.put("/auth/me/name", json={"full_name": text}).json()["full_name"] == text
    assert api.get(f"/scans/{text}").status_code in (404, 422)
    assert api.get("/scans", params={"after": text}).status_code == 400
    assert db.scalar(select(func.count()).select_from(User)) == 1


def test_a_script_in_a_field_comes_back_as_json_text(api: TestClient, db: Session) -> None:
    sign_in(api, add_user(db))
    script = "<script>alert(1)</script>"
    answer = api.put("/auth/me/name", json={"full_name": script})
    assert answer.headers["content-type"] == "application/json"
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert answer.json()["full_name"] == script  # the page escapes it (React)


def test_a_huge_body_is_refused_before_it_is_kept(api: TestClient) -> None:
    big = b'{"email": "' + b"a" * MAX_BODY_BYTES + b'"}'
    json_type = {"Content-Type": "application/json"}
    declared = api.post("/auth/login", content=big, headers=json_type)
    assert declared.status_code == 413
    assert declared.headers["x-content-type-options"] == "nosniff"
    read = 0

    def endless() -> Iterator[bytes]:
        nonlocal read
        while read < 50 * MAX_BODY_BYTES:
            read += 64 * 1024
            yield b" " * 64 * 1024

    in_pieces = api.post("/auth/login", content=endless(), headers=json_type)
    assert in_pieces.status_code == 413
    ok = api.post("/auth/login", json={"email": "a@example.com", "password": "x" * 100})
    assert ok.status_code == 401


# ------------------------------------------------------------------ browser (section 7)


def test_https_is_enforced_in_production_only(settings: Settings) -> None:
    prod = TestClient(create_app(settings.model_copy(update={"app_env": "production"})))
    for answer in (prod.get("/health"), prod.post("/auth/logout")):
        assert answer.headers["strict-transport-security"] == "max-age=31536000"
    here = TestClient(create_app(settings)).get("/health")
    assert "strict-transport-security" not in here.headers


# ------------------------------------------------------------------ logs (section 12)


def test_nothing_secret_in_the_logs(
    make_api: ApiFactory,
    db: Session,
    settings: Settings,
    outbox: Outbox,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Sign-in, a wrong password, two-factor, a reset link: every log line of every library."""
    api = make_api()
    user = add_user(db)
    totp_secret = turn_on_2fa(db, settings, user)
    chosen = "a new and long passphrase 77"
    with caplog.at_level(logging.DEBUG):
        api.post("/auth/login", json={"email": user.email, "password": "a wrong password 123"})
        api.post("/auth/login", json={"email": user.email, "password": PASSWORD})
        api.post("/auth/login/2fa", json={"code": "123456"})
        api.post("/auth/password-reset/request", json={"email": user.email})
        token = outbox.sent[-1].body.split("#token=")[1].split()[0]
        api.post("/auth/password-reset/confirm", json={"token": token, "password": chosen})
    secrets = [PASSWORD, "a wrong password 123", chosen, token, totp_secret, *api.cookies.values()]
    secrets += [settings.session_secret.get_secret_value(), settings.master_key.get_secret_value()]
    logged = "\n".join(record.getMessage() for record in caplog.records)
    audit = "\n".join(str(row.details) for row in db.scalars(select(AuditLog)))
    for secret in secrets:
        assert secret and secret not in logged and secret not in audit


def test_the_access_log_has_no_queries() -> None:
    hide_queries()
    hide_queries()
    log = logging.getLogger("uvicorn.access")
    assert sum(isinstance(one, WithoutQuery) for one in log.filters) == 1
    path = "/auth/google/callback?code=one-time-code&state=abc"
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", path, "1.1", 303), None,
    )  # fmt: skip
    assert log.filter(record)
    assert record.getMessage() == '127.0.0.1:1 - "GET /auth/google/callback HTTP/1.1" 303'


def test_a_database_error_does_not_print_the_values(db: Session) -> None:
    with pytest.raises(DBAPIError) as caught:
        db.execute(select(func.sqrt(-1), func.length("a very secret value"))).all()
    db.rollback()
    assert "a very secret value" not in str(caught.value)
