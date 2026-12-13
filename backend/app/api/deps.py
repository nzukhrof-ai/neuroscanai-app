"""Shared FastAPI dependencies. Tests replace these with app.dependency_overrides."""

from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Annotated

import anyio
from fastapi import Depends, Request
from redis import Redis
from sqlalchemy.orm import Session

from app.core.client_ip import client_ip
from app.core.config import Settings
from app.core.mailer import Mailer, SmtpMailer
from app.core.rate_limit import RateLimiter, RedisContext
from app.db.session import get_db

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


def get_redis(settings: SettingsDep) -> RedisContext:
    return RedisContext(_redis_client(str(settings.redis_url)))


RedisDep = Annotated[RedisContext, Depends(get_redis)]


def get_limiter(redis: RedisDep) -> RateLimiter:
    return RateLimiter(redis)


LimiterDep = Annotated[RateLimiter, Depends(get_limiter)]


def get_mailer(settings: SettingsDep) -> Mailer:
    return SmtpMailer(settings.smtp_host, settings.smtp_port, settings.mail_from)


MailerDep = Annotated[Mailer, Depends(get_mailer)]


def get_sleep() -> Sleep:
    """Waits without holding a worker thread. Tests swap it for one that only records."""
    return anyio.sleep


SleepDep = Annotated[Sleep, Depends(get_sleep)]


def get_client_ip(request: Request, settings: SettingsDep) -> str:
    return client_ip(request, settings.trusted_proxy_networks)


ClientIpDep = Annotated[str, Depends(get_client_ip)]
