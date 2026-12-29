"""/auth/2fa: turn the authenticator app on or off, and make new recovery codes.

All need a signed-in session and the CSRF header. Turning it off and new recovery codes also need
the password again and a current code (app/services/two_factor.py explains why).
"""

from fastapi import APIRouter, BackgroundTasks, Response, status
from fastapi.responses import JSONResponse

from app.api.cookies import clear_device_cookie
from app.api.deps import (
    CipherDep,
    ClientIpDep,
    CurrentSessionDep,
    DbDep,
    LimiterDep,
    MailerDep,
    SettingsDep,
)
from app.core.mailer import OutgoingEmail, send_quietly
from app.core.rate_limit import Limit
from app.schemas.auth import (
    MessageOut,
    RecoveryCodesOut,
    RememberedDevicesOut,
    TwoFactorChangeIn,
    TwoFactorConfirmIn,
    TwoFactorSetupIn,
    TwoFactorSetupOut,
)
from app.services import trusted_devices, two_factor
from app.services.two_factor import Outcome, Result

router = APIRouter(prefix="/auth/2fa", tags=["two-factor"])

# Per account: enough for a person fumbling with a phone, far too few for guessing.
TWO_FACTOR_PER_USER = Limit("2fa-user", 20, 15 * 60)

SAVE_CODES = (
    "Save these recovery codes somewhere safe. Each works once if you lose your phone. "
    "They are shown only now."
)
TURNED_OFF = "Two-factor authentication is off."

_REFUSED: dict[Outcome, tuple[int, str]] = {
    Outcome.WRONG_PASSWORD: (status.HTTP_401_UNAUTHORIZED, "Password is incorrect."),
    Outcome.WRONG_CODE: (
        status.HTTP_401_UNAUTHORIZED,
        "The code is incorrect. Check the time on your phone and try again.",
    ),
    Outcome.LOCKED: (
        status.HTTP_429_TOO_MANY_REQUESTS,
        "Too many failed attempts. Try again later.",
    ),
    Outcome.SIGN_IN_AGAIN: (
        status.HTTP_403_FORBIDDEN,
        "For your security, sign in again before you do this.",
    ),
    Outcome.ALREADY_ON: (status.HTTP_409_CONFLICT, "Two-factor authentication is already on."),
    Outcome.NOT_ON: (status.HTTP_409_CONFLICT, "Two-factor authentication is not on."),
    Outcome.NOT_STARTED: (
        status.HTTP_409_CONFLICT,
        "Start the setup first, then enter a code from the app.",
    ),
    Outcome.ADMIN_NEEDS_2FA: (
        status.HTTP_403_FORBIDDEN,
        "Admin accounts must keep two-factor authentication on.",
    ),
    Outcome.CODE_NEEDED: (
        status.HTTP_401_UNAUTHORIZED,
        "Enter a code from your authenticator app.",
    ),
}


def queue_emails(
    background: BackgroundTasks, mailer: MailerDep, emails: list[OutgoingEmail]
) -> None:
    for email in emails:
        background.add_task(send_quietly, mailer, email)


def refusal(result: Result, background: BackgroundTasks) -> JSONResponse:
    code, detail = _REFUSED[result.outcome]
    headers = {"Retry-After": str(result.retry_after)} if result.retry_after else None
    # Returned, not raised, so a queued "account locked" email is still sent (D24).
    return JSONResponse(
        status_code=code, content={"detail": detail}, headers=headers, background=background
    )


@router.post("/setup", response_model=TwoFactorSetupOut)
def setup(
    body: TwoFactorSetupIn,
    current: CurrentSessionDep,
    background: BackgroundTasks,
    db: DbDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    cipher: CipherDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> TwoFactorSetupOut | JSONResponse:
    """Step 1: a new secret for the app (QR link). Nothing changes until it is confirmed."""
    limiter.hit(TWO_FACTOR_PER_USER, str(current.user.id))
    user = two_factor.lock_user(db, current.user.id)
    if user is None:
        raise RuntimeError("signed-in user not found")
    result = two_factor.start_setup(
        db,
        cipher,
        user,
        password=body.password,
        session_id=current.session_id,
        ip=ip,
        origin=settings.cors_origin,
    )
    queue_emails(background, mailer, result.emails)
    if result.outcome is not Outcome.OK or result.otpauth_uri is None or result.secret is None:
        return refusal(result, background)
    return TwoFactorSetupOut(otpauth_uri=result.otpauth_uri, secret=result.secret)


@router.post("/confirm", response_model=RecoveryCodesOut)
def confirm(
    body: TwoFactorConfirmIn,
    current: CurrentSessionDep,
    background: BackgroundTasks,
    db: DbDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    cipher: CipherDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> RecoveryCodesOut | JSONResponse:
    """Step 2: a code from the app turns it on. Returns the recovery codes, once."""
    limiter.hit(TWO_FACTOR_PER_USER, str(current.user.id))
    user = two_factor.lock_user(db, current.user.id)
    if user is None:
        raise RuntimeError("signed-in user not found")
    result = two_factor.confirm_setup(
        db,
        cipher,
        user,
        code=body.code,
        session_id=current.session_id,
        ip=ip,
        origin=settings.cors_origin,
    )
    queue_emails(background, mailer, result.emails)
    if result.outcome is not Outcome.OK:
        return refusal(result, background)
    return RecoveryCodesOut(recovery_codes=result.recovery_codes, detail=SAVE_CODES)


@router.post("/disable", response_model=MessageOut)
def disable(
    body: TwoFactorChangeIn,
    current: CurrentSessionDep,
    background: BackgroundTasks,
    db: DbDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    cipher: CipherDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> MessageOut | JSONResponse:
    limiter.hit(TWO_FACTOR_PER_USER, str(current.user.id))
    user = two_factor.lock_user(db, current.user.id)
    if user is None:
        raise RuntimeError("signed-in user not found")
    result = two_factor.disable(
        db,
        cipher,
        user,
        password=body.password,
        code=body.code,
        session_id=current.session_id,
        ip=ip,
        origin=settings.cors_origin,
    )
    queue_emails(background, mailer, result.emails)
    if result.outcome is not Outcome.OK:
        return refusal(result, background)
    return MessageOut(message=TURNED_OFF)


@router.post("/recovery-codes", response_model=RecoveryCodesOut)
def recovery_codes(
    body: TwoFactorChangeIn,
    current: CurrentSessionDep,
    background: BackgroundTasks,
    db: DbDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    cipher: CipherDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> RecoveryCodesOut | JSONResponse:
    """Ten new recovery codes; the old ones stop working."""
    limiter.hit(TWO_FACTOR_PER_USER, str(current.user.id))
    user = two_factor.lock_user(db, current.user.id)
    if user is None:
        raise RuntimeError("signed-in user not found")
    result = two_factor.regenerate_recovery_codes(
        db,
        cipher,
        user,
        password=body.password,
        code=body.code,
        session_id=current.session_id,
        ip=ip,
        origin=settings.cors_origin,
    )
    queue_emails(background, mailer, result.emails)
    if result.outcome is not Outcome.OK:
        return refusal(result, background)
    return RecoveryCodesOut(recovery_codes=result.recovery_codes, detail=SAVE_CODES)


@router.get("/devices", response_model=RememberedDevicesOut)
def remembered_devices(current: CurrentSessionDep, db: DbDep) -> RememberedDevicesOut:
    """How many browsers may skip the code (D252)."""
    return RememberedDevicesOut(count=trusted_devices.count(db, current.user.id))


@router.delete("/devices", status_code=status.HTTP_204_NO_CONTENT)
def forget_devices(current: CurrentSessionDep, db: DbDep, ip: ClientIpDep) -> Response:
    """Every browser must enter the code again. It only takes rights away, so no password."""
    trusted_devices.forget_on_request(db, user_id=current.user.id, ip=ip)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_device_cookie(response)
    return response
