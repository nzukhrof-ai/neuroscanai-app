"""Redis rate limits."""

import pytest
from redis import Redis

from app.core.rate_limit import (
    Limit,
    RateLimitedError,
    RateLimiter,
    RedisContext,
    RedisUnavailableError,
    email_subject,
)

LIMIT = Limit("test", max_hits=3, window_seconds=60)


def test_allows_up_to_the_limit_then_refuses(redis: RedisContext) -> None:
    limiter = RateLimiter(redis, clock=lambda: 1_000_000.0)
    for _ in range(3):
        limiter.hit(LIMIT, "198.51.100.1")
    with pytest.raises(RateLimitedError) as refused:
        limiter.hit(LIMIT, "198.51.100.1")
    # 1_000_000 is 40 s into a 60 s window.
    assert refused.value.retry_after == 20


def test_subjects_are_counted_separately(redis: RedisContext) -> None:
    limiter = RateLimiter(redis, clock=lambda: 1_000_000.0)
    for _ in range(3):
        limiter.hit(LIMIT, "198.51.100.1")
    limiter.hit(LIMIT, "198.51.100.2")  # a different address is not affected


def test_new_window_starts_fresh(redis: RedisContext) -> None:
    now = [1_000_000.0]
    limiter = RateLimiter(redis, clock=lambda: now[0])
    for _ in range(3):
        limiter.hit(LIMIT, "a")
    now[0] += 60
    limiter.hit(LIMIT, "a")


def test_counters_expire_with_their_window(redis: RedisContext) -> None:
    RateLimiter(redis).hit(LIMIT, "a")
    keys = list(redis.client.scan_iter(match=f"{redis.prefix}rl:test:a:*"))
    assert len(keys) == 1
    assert 0 < int(redis.client.ttl(keys[0])) <= 60


def test_allow_answers_without_raising(redis: RedisContext) -> None:
    limiter = RateLimiter(redis)
    assert [limiter.allow(LIMIT, "b") for _ in range(4)] == [True, True, True, False]


def test_email_subject_is_a_hash_of_the_normalized_email() -> None:
    assert email_subject("  Sana@Example.com ") == email_subject("sana@example.com")
    assert "sana" not in email_subject("sana@example.com")
    assert len(email_subject("sana@example.com")) == 64


def test_unreachable_redis_refuses_instead_of_allowing() -> None:
    # Nothing listens on port 1; the limiter must fail closed.
    dead = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.5, socket_timeout=0.5)
    with pytest.raises(RedisUnavailableError):
        RateLimiter(RedisContext(dead)).hit(LIMIT, "a")


def test_a_shared_network_raises_only_the_limits_per_address(redis: RedisContext) -> None:  # D256
    limiter = RateLimiter(redis, clock=lambda: 1_000_000.0, shared_network_factor=3)
    per_ip, per_email = Limit("some-ip", 2, 60), Limit("some-email", 2, 60)
    assert [limiter.allow(per_ip, "a") for _ in range(7)] == [True] * 6 + [False]
    assert [limiter.allow(per_email, "a") for _ in range(3)] == [True, True, False]
