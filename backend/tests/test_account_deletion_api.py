"""POST /auth/me/delete: everything of one user goes, everything of everyone else stays, and only
the owner can do it. Real database and files; synthetic data only."""

import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.api.cookies import ACCESS_COOKIE
from app.core.config import Settings
from app.core.mailer import OutgoingEmail
from app.core.rate_limit import RateLimiter, RedisContext
from app.core.time import utcnow
from app.db.base import Base
from app.inference.contract import TumorLabel
from app.models import (
    Analysis,
    AuditLog,
    EmailToken,
    EmailTokenPurpose,
    ExternalIdentity,
    IdentityProvider,
    RecoveryCode,
    RefreshToken,
    ReportRecord,
    Scan,
    TrustedDevice,
    User,
    UserRole,
)
from app.reports.mock import MockReportWriter
from app.services import account_deletion, sessions, two_factor, uploads
from app.services import reports as report_service
from app.services import scans as scan_service
from app.services.audit import verify_chain
from app.services.storage import FileStore
from app.worker.report_job import process_report
from tests import synthetic
from tests.conftest import ApiFactory, Outbox
from tests.helpers import OCTET, PASSWORD, add_user, audit_events, turn_on_2fa
from tests.test_profile_photo_api import picture
from tests.test_reports_api import ask_and_write
from tests.test_reports_api import finished_scan as scan_with_card
from tests.test_scan_files_api import MASTER, finished_scan, sign_in
from tests.test_scan_list_api import add_scan, files_on_disk

DELETE = "/auth/me/delete"
PROOF = {"password": PASSWORD, "confirm": True}


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def client(make_api: ApiFactory, store: FileStore) -> TestClient:
    return make_api(storage_dir=store.root)


def rows(db: Session) -> dict[str, int]:
    """Rows in every table except the audit log, so a table added later is covered too."""
    return {
        table.name: db.scalar(select(func.count()).select_from(table)) or 0
        for table in Base.metadata.sorted_tables
        if table.name != AuditLog.__tablename__
    }


def fill(client: TestClient, db: Session, store: FileStore, user: User) -> None:
    """Something in every table that can point to a user."""
    scan = scan_with_card(db, store, user)
    ask_and_write(client, db, store, scan)
    report = f"/scans/{scan.id}/report"
    edit = {
        "section": "findings",
        "index": 0,
        "text": "This is a meningioma.",
        "version": client.get(report).json()["review"]["version"],
        "confirm": True,
    }
    edited = client.post(f"{report}/edits", json=edit)
    assert edited.status_code == 200, edited.text
    patient = {"name": "Test Patient 001", "patient_id": "TEST-0001"}
    assert client.put(f"/scans/{scan.id}/patient-details", json=patient).status_code == 200
    version = client.get(report).json()["review"]["version"]
    approved = client.post(
        f"{report}/approval",
        json={"name": "Dr. Example Reviewer", "version": version, "confirm": True},
    )
    assert approved.status_code == 200, approved.text
    named = finished_scan(db, store, user)
    saved = client.put(f"/scans/{named.id}/patient-details", json={"name": "Test Patient 001"})
    assert saved.status_code == 200, saved.text
    photo = client.put("/auth/me/photo", content=picture(), headers=OCTET)
    assert photo.status_code == 200, photo.text
    now = utcnow()
    db.add_all(
        [
            ExternalIdentity(
                user_id=user.id,
                provider=IdentityProvider.GOOGLE,
                subject="1",
                email="g@example.com",
            ),
            RecoveryCode(user_id=user.id, code_hash=bytes(32)),
            TrustedDevice(user_id=user.id, token_hash=bytes(32), expires_at=now),
            EmailToken(
                user_id=user.id,
                purpose=EmailTokenPurpose.RESET_PASSWORD,
                token_hash=bytes(32),
                expires_at=now,
            ),
        ]
    )
    db.commit()


def test_everything_of_the_user_goes_and_nothing_of_anyone_else(
    client: TestClient, db: Session, store: FileStore, outbox: Outbox
) -> None:
    other = add_user(db, "other@example.com")
    finished_scan(db, store, other)
    before = (rows(db), files_on_disk(store))
    user = sign_in(client, db)
    user_id = user.id
    fill(client, db, store, user)
    assert all(count > 0 for count in rows(db).values()), "a table is not covered: extend fill()"
    own_files = rows(db)["stored_files"] - before[0]["stored_files"]
    assert own_files == 4

    response = client.post(DELETE, json=PROOF)
    assert response.status_code == 204
    db.expire_all()
    assert (rows(db), files_on_disk(store)) == before
    assert db.get(User, user_id) is None

    entry = audit_events(db)[-1]
    assert (entry.event_type, entry.actor_user_id) == ("account.deleted", user_id)
    assert entry.details == {"ip": "testclient", "scans": 2, "files": own_files}
    assert verify_chain(db).ok
    assert [(e.kind, e.to) for e in outbox.sent] == [("account_deleted", "clinician@example.com")]


def test_every_device_is_signed_out_and_the_address_is_free_again(
    client: TestClient, db: Session
) -> None:
    sign_in(client, db)
    cookies = dict(client.cookies)
    assert client.post(DELETE, json=PROOF).status_code == 204
    assert ACCESS_COOKIE not in client.cookies
    client.cookies.update(cookies)  # a copy of the session, as on another device
    assert client.get("/auth/me").status_code == 401
    assert client.post("/auth/refresh").status_code == 401
    client.cookies.delete(ACCESS_COOKIE)
    body = {"email": "clinician@example.com", "password": PASSWORD}
    assert client.post("/auth/login", json=body).json() == {
        "detail": "Email or password is incorrect."
    }
    add_user(db)  # the same address can register again


def test_needs_the_password_the_box_and_a_session(client: TestClient, db: Session) -> None:
    user = sign_in(client, db)
    assert client.post(DELETE, json={"password": PASSWORD}).status_code == 422
    assert client.post(DELETE, json={**PROOF, "confirm": False}).status_code == 422
    assert client.post(DELETE, json={"confirm": True}).status_code == 401
    assert client.post(DELETE, json={**PROOF, "password": "wrong one"}).status_code == 401
    db.refresh(user)
    assert user.failed_login_count == 2  # counts toward the sign-in lockout
    client.cookies.delete(ACCESS_COOKIE)
    assert client.post(DELETE, json=PROOF).status_code == 401
    assert db.get(User, user.id) is not None


def test_wrong_passwords_lock_the_account_and_warn_the_owner(
    client: TestClient, db: Session, outbox: Outbox
) -> None:
    user = sign_in(client, db)
    user.failed_login_count = 9
    db.commit()
    assert client.post(DELETE, json={**PROOF, "password": "wrong one"}).status_code == 401
    assert outbox.kinds() == ["account_locked"]
    locked = client.post(DELETE, json=PROOF)
    assert locked.status_code == 429
    assert int(locked.headers["retry-after"]) > 0
    assert db.get(User, user.id) is not None


def test_needs_a_code_when_the_app_is_on(
    client: TestClient, db: Session, settings: Settings
) -> None:
    user = sign_in(client, db)
    secret = turn_on_2fa(db, settings, user)
    assert client.post(DELETE, json=PROOF).status_code == 401
    assert client.post(DELETE, json={**PROOF, "code": "000000"}).status_code == 401
    good = {**PROOF, "code": pyotp.TOTP(secret).now()}
    assert client.post(DELETE, json=good).status_code == 204


def test_an_account_without_a_password_needs_a_recent_sign_in(
    client: TestClient, db: Session
) -> None:
    user = sign_in(client, db)
    user.password_hash = None
    token = db.scalars(select(RefreshToken)).one()
    started = token.created_at
    token.created_at = started - 2 * two_factor.RECENT_SIGN_IN
    db.commit()
    old = client.post(DELETE, json={"confirm": True})
    assert (old.status_code, "sign in again" in old.json()["detail"]) == (403, True)
    token.created_at = started
    db.commit()
    assert client.post(DELETE, json={"confirm": True}).status_code == 204


def test_an_admin_is_refused_before_the_password_is_looked_at(
    client: TestClient, db: Session, settings: Settings
) -> None:
    user = sign_in(client, db)
    turn_on_2fa(db, settings, user)
    user.role = UserRole.ADMIN
    db.commit()
    refused = client.post(DELETE, json={**PROOF, "password": "wrong one"})
    assert refused.status_code == 403
    assert "change its role first" in refused.json()["detail"]
    db.refresh(user)
    assert user.failed_login_count == 0


def test_a_file_that_is_in_use_does_not_stop_the_deletion(
    client: TestClient, db: Session, store: FileStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = sign_in(client, db)
    finished_scan(db, store, user)

    def in_use(_self: Path, missing_ok: bool = False) -> None:
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", in_use)
        assert client.post(DELETE, json=PROOF).status_code == 204
    assert files_on_disk(store) != []  # unreadable: the keys went with the rows
    assert rows(db)["stored_files"] == 0


# ---------------------------------------------------------------- at the same moment


def delete_account(engine: Engine, store: FileStore, user_id: uuid.UUID) -> OutgoingEmail:
    with Session(engine, expire_on_commit=False) as db:
        user = two_factor.lock_user(db, user_id, rows_may_be_added=True)
        assert user is not None
        return account_deletion.delete_own_account(db, store, user=user, ip="test")


def test_an_upload_still_arriving_leaves_nothing_behind(
    committed: Engine, store: FileStore, redis: RedisContext
) -> None:
    picture = synthetic.png()
    with Session(committed, expire_on_commit=False) as db:
        user = add_user(db, "parallel@example.com")

    def chunks() -> Iterator[bytes]:
        yield picture
        delete_account(committed, store, user.id)

    with Session(committed) as db, pytest.raises(uploads.UploadRefusedError) as refused:
        uploads.receive(db, store, redis, user=user, chunks=chunks(), declared_bytes=None)
    assert refused.value.reason is uploads.Refusal.ACCOUNT_GONE
    assert files_on_disk(store) == []


def test_never_deadlocks_with_reports_and_renewed_sessions(
    committed: Engine, store: FileStore, redis: RedisContext
) -> None:
    """Real parallel connections, so the locks are real. Every round ends with the account gone."""
    problems: list[BaseException] = []

    for _ in range(10):
        with Session(committed, expire_on_commit=False) as db:
            owner = add_user(db, f"parallel-{uuid.uuid4().hex}@example.com")
            user_id = owner.id
            scan_id = add_scan(db, owner, label=TumorLabel.NO_TUMOR).id
            raw = sessions.start_session(
                db, user_id=user_id, user_agent=None, secret="s" * 32
            ).refresh_token

        def ask(owner: User = owner, scan_id: uuid.UUID = scan_id) -> None:
            with Session(committed) as db:
                report_service.request_report(
                    db, redis, RateLimiter(redis), user=owner, scan_id=scan_id
                )
                record_id = db.scalar(
                    select(ReportRecord.id)
                    .join(Analysis, Analysis.id == ReportRecord.analysis_id)
                    .where(Analysis.scan_id == scan_id)
                )
                if record_id is not None:
                    process_report(db, store, record_id, writer=MockReportWriter())

        def renew(raw: str = raw) -> None:
            with Session(committed) as db:
                sessions.rotate(db, raw=raw, user_agent=None, ip="test", secret="s" * 32)

        def remove(user_id: uuid.UUID = user_id) -> None:
            delete_account(committed, store, user_id)

        def run(job: Callable[[], None]) -> None:
            try:
                job()
            except (report_service.NoResultError, scan_service.ScanNotFoundError):
                pass  # the deletion was first
            except BaseException as exc:
                problems.append(exc)

        threads = [threading.Thread(target=run, args=(job,)) for job in (ask, renew, remove)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        with Session(committed) as db:
            assert db.get(User, user_id) is None
            assert db.get(Scan, scan_id) is None
    assert problems == []
    assert files_on_disk(store) == []
