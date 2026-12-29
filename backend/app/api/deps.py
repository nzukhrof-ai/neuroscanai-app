"""Shared FastAPI dependencies. Tests replace these with app.dependency_overrides."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import anyio
from fastapi import Depends, HTTPException, Request, status
from redis import Redis
from sqlalchemy.orm import Session

from app.api.cookies import ACCESS_COOKIE
from app.core.client_ip import client_ip
from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.google_oidc import GoogleClient
from app.core.mailer import Mailer, make_mailer
from app.core.rate_limit import RateLimiter, RedisContext
from app.core.tokens import read_access_token
from app.db.session import get_db
from app.models import User
from app.services.patient_details import PatientVault
from app.services.profile_photo import PhotoVault
from app.services.review_store import ReviewVault
from app.services.sessions import session_active
from app.services.storage import FileStore

Sleep = Callable[[float], Awaitable[None]]

REDIS_TIMEOUT_SECONDS = 2.0


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DbDep = Annotated[Session, Depends(get_db)]


@lru_cache
def _redis_client(url: str) -> Redis:
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_timeout=REDIS_TIMEOUT_SECONDS,
        socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
    )


@lru_cache
def _cipher(master_key: bytes) -> FieldCipher:
    return FieldCipher(master_key)


def get_cipher(settings: SettingsDep) -> FieldCipher:
    return _cipher(settings.master_key_bytes)


CipherDep = Annotated[FieldCipher, Depends(get_cipher)]


@lru_cache
def _file_store(root: Path, master_key: bytes) -> FileStore:
    return FileStore(root, master_key)


def get_file_store(settings: SettingsDep) -> FileStore:
    return _file_store(settings.storage_dir, settings.master_key_bytes)


FileStoreDep = Annotated[FileStore, Depends(get_file_store)]


@lru_cache
def _patient_vault(master_key: bytes) -> PatientVault:
    return PatientVault(master_key)


def get_patient_vault(settings: SettingsDep) -> PatientVault:
    return _patient_vault(settings.master_key_bytes)


PatientVaultDep = Annotated[PatientVault, Depends(get_patient_vault)]


@lru_cache
def _review_vault(master_key: bytes) -> ReviewVault:
    return ReviewVault(master_key)


def get_review_vault(settings: SettingsDep) -> ReviewVault:
    return _review_vault(settings.master_key_bytes)


ReviewVaultDep = Annotated[ReviewVault, Depends(get_review_vault)]


@lru_cache
def _photo_vault(master_key: bytes) -> PhotoVault:
    return PhotoVault(master_key)


def get_photo_vault(settings: SettingsDep) -> PhotoVault:
    return _photo_vault(settings.master_key_bytes)


PhotoVaultDep = Annotated[PhotoVault, Depends(get_photo_vault)]


def get_google(request: Request) -> GoogleClient | None:
    """None when Sign in with Google is not configured. Built once per app (keeps Google's keys)."""
    google: GoogleClient | None = getattr(request.app.state, "google", None)
    return google


GoogleDep = Annotated[GoogleClient | None, Depends(get_google)]


def get_redis(settings: SettingsDep) -> RedisContext:
    return RedisContext(_redis_client(str(settings.redis_url)))


RedisDep = Annotated[RedisContext, Depends(get_redis)]


def get_limiter(redis: RedisDep, settings: SettingsDep) -> RateLimiter:
    return RateLimiter(redis, shared_network_factor=settings.shared_network_factor)


LimiterDep = Annotated[RateLimiter, Depends(get_limiter)]


def get_mailer(settings: SettingsDep) -> Mailer:
    return make_mailer(settings)


MailerDep = Annotated[Mailer, Depends(get_mailer)]


def get_sleep() -> Sleep:
    """Waits without holding a worker thread. Tests swap it for one that only records."""
    return anyio.sleep


SleepDep = Annotated[Sleep, Depends(get_sleep)]


def get_client_ip(request: Request, settings: SettingsDep) -> str:
    return client_ip(request, settings.trusted_proxy_networks, settings.client_ip_header)


ClientIpDep = Annotated[str, Depends(get_client_ip)]

SIGN_IN_REQUIRED = "Sign in to continue."


@dataclass(frozen=True)
class CurrentSession:
    user: User
    session_id: uuid.UUID


def get_current_session(request: Request, db: DbDep, settings: SettingsDep) -> CurrentSession:
    """The signed-in user. 401 unless the access token is valid AND its session is still active."""
    token = request.cookies.get(ACCESS_COOKIE)
    claims = (
        read_access_token(token, secret=settings.session_secret.get_secret_value())
        if token
        else None
    )
    if claims is None or not session_active(
        db, user_id=claims.user_id, session_id=claims.session_id
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=SIGN_IN_REQUIRED)
    user = db.get(User, claims.user_id)
    if user is None or not user.is_email_verified:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=SIGN_IN_REQUIRED)
    return CurrentSession(user=user, session_id=claims.session_id)


CurrentSessionDep = Annotated[CurrentSession, Depends(get_current_session)]
