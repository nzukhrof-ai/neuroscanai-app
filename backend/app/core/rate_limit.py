"""Rate limits in Redis (SECURITY.md section 10).

Fixed windows: a counter per (limit, subject, window) that expires with the window.
Subjects are IP addresses or a SHA-256 of the email, so Redis never holds email addresses.
If Redis cannot be reached, requests are refused (fail closed) rather than allowed unlimited.
"""

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass

from redis import Redis
from redis.exceptions import RedisError

from app.core.emails import normalize_email


class RateLimitedError(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__(f"rate limited, retry after {retry_after} s")
        self.retry_after = retry_after


class RedisUnavailableError(Exception):
    """Redis could not be reached; the request is refused."""


@dataclass(frozen=True)
class RedisContext:
    """A Redis client plus the key prefix this app writes under (tests use their own prefix)."""

    client: Redis
    prefix: str = "ns:"

    def key(self, *parts: str) -> str:
        return self.prefix + ":".join(parts)


@dataclass(frozen=True)
class Limit:
    name: str
    max_hits: int
    window_seconds: int

    @property
    def per_address(self) -> bool:
        """Counts an IP address, not an account."""
        return self.name.endswith("-ip")


def email_subject(email: str) -> str:
    return hashlib.sha256(normalize_email(email).encode("utf-8")).hexdigest()


class RateLimiter:
    def __init__(
        self,
        redis: RedisContext,
        clock: Callable[[], float] = time.time,
        *,
        shared_network_factor: int = 1,
    ) -> None:
        """`shared_network_factor` multiplies the limits per IP address only (D256)."""
        self._factor = shared_network_factor
        self._redis = redis
        self._clock = clock

    def hit(self, limit: Limit, subject: str) -> None:
        """Count one request. Raises RateLimitedError once the limit for this window is passed."""
        now = int(self._clock())
        window = now // limit.window_seconds
        key = self._redis.key("rl", limit.name, subject, str(window))
        try:
            pipe = self._redis.client.pipeline()
            pipe.incr(key)
            pipe.expire(key, limit.window_seconds, nx=True)
            count = int(pipe.execute()[0])
        except RedisError as exc:
            raise RedisUnavailableError from exc
        allowed = limit.max_hits * (self._factor if limit.per_address else 1)
        if count > allowed:
            raise RateLimitedError(retry_after=limit.window_seconds - now % limit.window_seconds)

    def allow(self, limit: Limit, subject: str) -> bool:
        """Like hit(), but answers True/False, for limits that are applied silently."""
        try:
            self.hit(limit, subject)
        except RateLimitedError:
            return False
        return True
