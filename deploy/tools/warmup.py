"""One 3D analysis with its report on the running server, so that the models are warm and we know it works.

    uv run python ../deploy/tools/warmup.py --url http://127.0.0.1:18080      (from backend/)

It goes the way of a real visitor: signs in, uploads a T1C and a T2, waits for the result, asks for the
report. The scan is drawn (make_warmup_scan.py), the account is made for this and deleted at the end with
everything in it. Prints how long every step took. Exit code 1 if something failed.
"""

import argparse
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
import uuid
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.core.config import get_settings
from app.core.passwords import hash_password
from app.core.time import utcnow
from app.db.session import make_engine
from app.models import Analysis, User, UserRole
from app.services.account_deletion import delete_own_account
from app.services.storage import FileStore
from app.services.two_factor import lock_user
from make_warmup_scan import draw
from sqlalchemy import select
from sqlalchemy.orm import Session

WAIT_SECONDS = 20 * 60


class Api:
    """The few calls needed. Python's own cookie jar would not send Secure cookies over this
    computer's plain HTTP, so the cookies are kept by hand."""

    def __init__(self, url: str) -> None:
        self.url, self.cookies, self.csrf = url.rstrip("/"), dict[str, str](), ""

    def call(
        self, method: str, path: str, body: bytes | None = None, kind: str = ""
    ) -> Any:
        request = urllib.request.Request(self.url + path, data=body, method=method)
        request.add_header(
            "Cookie", "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        )
        request.add_header("X-CSRF-Token", self.csrf)
        if kind:
            request.add_header("Content-Type", kind)
        try:
            with urllib.request.urlopen(request, timeout=120) as reply:
                text, headers = reply.read(), reply.headers
        except urllib.error.HTTPError as exc:
            raise SystemExit(
                f"{method} {path}: HTTP {exc.code} {exc.read()[:300]!r}"
            ) from None
        for line in headers.get_all("Set-Cookie") or []:
            self.cookies |= {k: m.value for k, m in SimpleCookie(line).items()}
        return json.loads(text) if text else None

    def sign_in(self, email: str, password: str) -> None:
        self.csrf = self.call("GET", "/auth/csrf")["csrf_token"]
        login = json.dumps({"email": email, "password": password}).encode()
        self.call("POST", "/auth/login", login, "application/json")
        self.csrf = self.call("GET", "/auth/csrf")["csrf_token"]


def wait_for(api: Api, path: str, what: str) -> dict[str, Any]:
    ends, shown = time.monotonic() + WAIT_SECONDS, ""
    while time.monotonic() < ends:
        found: dict[str, Any] = api.call("GET", path)
        now = str(found.get("progress") or found["status"])
        if now != shown:
            print(f"   {what}: {now}", flush=True)
            shown = now
        if found["status"] in ("done", "failed", "rejected"):
            return found
        time.sleep(1)
    raise SystemExit(f"{what}: not finished after {WAIT_SECONDS // 60} minutes")


def run(api: Api, session: Session) -> bool:
    t1c, t2 = draw()
    started = time.perf_counter()
    raw = "application/octet-stream"
    scan_id = api.call("POST", "/scans/studies", t1c, raw)["scan_id"]
    api.call("PUT", f"/scans/{scan_id}/sequences/t2", t2, raw)
    uploaded = time.perf_counter()
    scan = wait_for(api, f"/scans/{scan_id}", "analysis")
    analysed = time.perf_counter()
    if scan["status"] != "done":
        print(f"The analysis ended with: {scan['status']}. {scan['error'] or ''}")
        return False

    session.rollback()  # see what the worker has stored meanwhile
    details = session.scalar(
        select(Analysis.model_details).where(Analysis.scan_id == uuid.UUID(scan_id))
    )
    processing = (details or {}).get("processing", {})
    api.call("POST", f"/scans/{scan_id}/report", b"")
    report = wait_for(api, f"/scans/{scan_id}/report", "report")
    reported = time.perf_counter()

    print(f"\n{'step':36}{'seconds':>8}")
    print(f"{'upload':36}{uploaded - started:8.1f}")
    print(f"{'analysis, waiting included':36}{analysed - uploaded:8.1f}")
    for step in processing.get("steps", []):
        print(f"{'  ' + step['step']:36}{step['seconds']:8.1f}")
    print(f"{'report':36}{reported - analysed:8.1f}")
    print(f"{'all together':36}{reported - started:8.1f}")
    print(f"\n3D models ran on: {processing.get('device', 'unknown')}")
    if report["status"] != "done":
        print("The report failed.")
        return False
    if report.get("fallback"):
        print("The report used the fixed sentences: the language model did not answer.")
        return False
    print("The report was written by the language model.")
    return True


def delete_everything(session: Session, store: FileStore, user_id: uuid.UUID) -> None:
    session.rollback()
    owner = lock_user(session, user_id, rows_may_be_added=True)
    if owner is not None:
        delete_own_account(session, store, user=owner, ip="127.0.0.1")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    api = Api(parser.parse_args().url)
    settings = get_settings()
    store = FileStore(settings.storage_dir, settings.master_key_bytes)
    engine = make_engine(str(settings.database_url))
    email, password = (
        f"warmup-{uuid.uuid4().hex}@example.com",
        secrets.token_urlsafe(24),
    )
    try:
        with Session(engine, expire_on_commit=False) as session:
            user = User(
                email=email,
                password_hash=hash_password(password),
                role=UserRole.CLINICIAN,
                consented_at=utcnow(),
                email_verified_at=utcnow(),
            )
            session.add(user)
            session.commit()
            try:
                api.sign_in(email, password)
                return 0 if run(api, session) else 1
            finally:
                delete_everything(session, store, user.id)
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
