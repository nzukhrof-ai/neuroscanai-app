"""Confirming that the person at the screen is the account's owner: the password again, and a code
with the authenticator app on. For what a stolen session alone must not be able to do (D123)."""

from typing import Annotated

from fastapi import BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse

from app.api.deps import (
    CipherDep,
    ClientIpDep,
    CurrentSessionDep,
    DbDep,
    LimiterDep,
    MailerDep,
    SettingsDep,
)
from app.api.two_factor import TWO_FACTOR_PER_USER, queue_emails, refusal
from app.models import User
from app.schemas.auth import OwnerProofIn
from app.services import two_factor
from app.services.two_factor import Outcome


class OwnerNotConfirmedError(Exception):
    """Carries the answer to send, with the "account locked" email if this attempt locked it."""

    def __init__(self, response: JSONResponse) -> None:
        super().__init__("owner not confirmed")
        self.response = response


class OwnerCheck:
    def __init__(
        self,
        current: CurrentSessionDep,
        db: DbDep,
        limiter: LimiterDep,
        mailer: MailerDep,
        cipher: CipherDep,
        settings: SettingsDep,
        ip: ClientIpDep,
    ) -> None:
        self._current = current
        self._db = db
        self._limiter = limiter
        self._mailer = mailer
        self._cipher = cipher
        self._origin = settings.cors_origin
        self._ip = ip

    def confirm(self, proof: OwnerProofIn, *, rows_may_be_added: bool = False) -> User:
        """The signed-in user, with the row locked until the caller commits. Raises
        OwnerNotConfirmedError. A used code counts as used only once the caller commits."""
        self._limiter.hit(TWO_FACTOR_PER_USER, str(self._current.user.id))
        user = two_factor.lock_user(
            self._db, self._current.user.id, rows_may_be_added=rows_may_be_added
        )
        if user is None:
            raise RuntimeError("signed-in user not found")
        check = two_factor.confirm_owner(
            self._db,
            self._cipher,
            user,
            password=proof.password,
            code=proof.code,
            session_id=self._current.session_id,
            ip=self._ip,
            origin=self._origin,
        )
        if check.outcome is not Outcome.OK:
            self._db.commit()  # keeps the counted failure
            background = BackgroundTasks()
            queue_emails(background, self._mailer, check.emails)
            raise OwnerNotConfirmedError(refusal(check, background))
        return user


OwnerCheckDep = Annotated[OwnerCheck, Depends()]


async def owner_not_confirmed(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, OwnerNotConfirmedError):
        raise exc
    return exc.response
