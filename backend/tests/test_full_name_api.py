"""PUT /auth/me/name (D231): optional, only one's own, in the export, gone with the account, and
never in a log. Made-up names only."""

import io
import json
import logging
import zipfile

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.orm import Session

from app.core.rate_limit import Limit
from app.models import User
from app.schemas.auth import NAME_ERRORS, NAME_NOT_VALID
from app.services import accounts
from tests.helpers import PASSWORD, add_user, audit_events
from tests.test_scan_list_api import sign_in

URL = "/auth/me/name"
NAME = "Dr. Example Qxname"


def test_set_change_and_remove(api: TestClient, db: Session) -> None:
    user = sign_in(api, db)
    assert api.get("/auth/me").json()["full_name"] is None
    saved = api.put(URL, json={"full_name": f"  {NAME.replace(' ', '  ')} "})
    assert (saved.status_code, saved.json()["full_name"]) == (200, NAME)
    assert api.get("/auth/me").json() == saved.json()
    assert api.put(URL, json={"full_name": NAME}).status_code == 200  # the same is not a change
    assert api.put(URL, json={"full_name": " "}).json()["full_name"] is None
    assert api.get("/auth/me").json()["full_name"] is None
    changes = [e for e in audit_events(db) if e.event_type == "account.name_changed"]
    assert [(e.actor_user_id, e.details) for e in changes] == [(user.id, {})] * 2


@pytest.mark.parametrize("name", ["Qxname" * 21, "Qxname\u202e", "Qxname\u0000", 5])
def test_a_refused_name_is_not_repeated(api: TestClient, db: Session, name: object) -> None:
    sign_in(api, db)
    answer = api.put(URL, json={"full_name": name})
    assert answer.status_code == 422
    msg = NAME_ERRORS["full_name"]
    assert answer.json() == {"detail": [{"loc": ["body", "full_name"], "msg": msg}]}


def test_unknown_fields_and_signed_out_are_refused(api: TestClient, db: Session) -> None:
    assert api.put(URL, json={"full_name": NAME}).status_code == 401
    sign_in(api, db)
    answer = api.put(URL, json={"full_name": NAME, "role": "admin"})
    assert (answer.status_code, answer.json()) == (422, {"detail": NAME_NOT_VALID})
    assert db.scalars(select(User.full_name)).one() is None


def test_it_needs_the_csrf_header(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    answer = api.put(URL, json={"full_name": NAME}, headers={"X-CSRF-Token": "made-up"})
    assert answer.status_code == 403


def test_too_many_changes(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(accounts, "NAME_CHANGES_PER_USER", Limit("full-name-user", 1, 60))
    sign_in(api, db)
    assert api.put(URL, json={"full_name": NAME}).status_code == 200
    assert api.put(URL, json={"full_name": "Dr. Other"}).status_code == 429


def test_only_ones_own_name_changes(api: TestClient, db: Session) -> None:
    other = add_user(db, "other@example.com")
    sign_in(api, db)
    api.put(URL, json={"full_name": NAME})
    db.refresh(other)
    assert other.full_name is None


def test_in_the_export_never_in_a_log_and_gone_with_the_account(
    api: TestClient, db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    sign_in(api, db)
    api.put(URL, json={"full_name": NAME})
    answer = api.post("/auth/me/export", json={"password": PASSWORD})
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    assert json.loads(archive.read("account.json"))["full_name"] == NAME
    gone = api.post("/auth/me/delete", json={"password": PASSWORD, "confirm": True})
    assert gone.status_code == 204
    db.expire_all()
    assert db.scalars(select(User)).all() == []
    assert "Qxname" not in json.dumps([[e.event_type, e.details] for e in audit_events(db)])
    assert "Qxname" not in caplog.text


def test_migration_0016_up_and_down(alembic_config: Config, committed: Engine) -> None:
    """An older account keeps everything and has no name; going back removes only the name."""

    def columns() -> set[str]:
        return {column["name"] for column in inspect(committed).get_columns("users")}

    try:
        command.downgrade(alembic_config, "0015")
        assert "full_name" not in columns()
        with committed.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, role, consented_at) "
                    "VALUES (gen_random_uuid(), 'old@example.com', 'clinician', now())"
                )
            )
        command.upgrade(alembic_config, "0016")
        with committed.begin() as conn:
            assert conn.scalar(text("SELECT full_name FROM users")) is None
            conn.execute(text("UPDATE users SET full_name = 'Dr. Example'"))
        command.downgrade(alembic_config, "0015")
        assert "full_name" not in columns()
        with committed.connect() as conn:
            assert conn.scalars(text("SELECT email FROM users")).all() == ["old@example.com"]
    finally:
        command.upgrade(alembic_config, "head")
