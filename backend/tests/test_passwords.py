"""Argon2id hashing and password rules."""

import pytest
from argon2 import PasswordHasher, Type

from app.core import passwords
from app.core.passwords import (
    dummy_verify,
    hash_password,
    hasher_parameters,
    password_problems,
    verify_password,
)


def test_parameters_meet_owasp_minimum() -> None:
    time_cost, memory_kib, parallelism = hasher_parameters()
    assert memory_kib >= 19 * 1024
    assert time_cost >= 2
    assert parallelism == 1


def test_hash_is_argon2id_with_chosen_parameters() -> None:
    stored = hash_password("quiet-lantern-orbit-shelf")
    assert stored.startswith("$argon2id$")
    assert f"m={passwords.MEMORY_COST_KIB},t={passwords.TIME_COST},p={passwords.PARALLELISM}" in (
        stored
    )


def test_hash_never_contains_the_password() -> None:
    assert "quiet-lantern-orbit-shelf" not in hash_password("quiet-lantern-orbit-shelf")


def test_same_password_gives_different_hashes() -> None:
    assert hash_password("quiet-lantern-orbit-shelf") != hash_password("quiet-lantern-orbit-shelf")


def test_verify_right_and_wrong_password() -> None:
    stored = hash_password("quiet-lantern-orbit-shelf")
    assert verify_password(stored, "quiet-lantern-orbit-shelf").ok
    assert not verify_password(stored, "quiet-lantern-orbit-shelF").ok


def test_verify_garbage_hash_is_a_failure_not_a_crash() -> None:
    assert not verify_password("not-a-hash", "anything").ok


def test_unicode_is_normalized() -> None:
    # "e" + combining accent and the single character "é" are the same password (NFKC).
    stored = hash_password("café-mountain-river")
    assert verify_password(stored, "café-mountain-river").ok


def test_weaker_old_hash_is_flagged_for_rehash() -> None:
    old = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1, type=Type.ID)
    check = verify_password(old.hash("quiet-lantern-orbit-shelf"), "quiet-lantern-orbit-shelf")
    assert check.ok
    assert check.needs_rehash


def test_current_hash_needs_no_rehash() -> None:
    check = verify_password(hash_password("quiet-lantern-orbit-shelf"), "quiet-lantern-orbit-shelf")
    assert check.ok
    assert not check.needs_rehash


def test_dummy_verify_runs_a_real_argon2_check(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real_verify = passwords.verify_password

    def spy(stored: str, password: str) -> passwords.PasswordCheck:
        calls.append(stored)
        return real_verify(stored, password)

    monkeypatch.setattr(passwords, "verify_password", spy)
    dummy_verify("whatever-was-typed")
    assert len(calls) == 1
    assert calls[0].startswith(f"$argon2id$v=19$m={passwords.MEMORY_COST_KIB}")


@pytest.mark.parametrize(
    "password",
    [
        "short-pass",  # under 12 characters
        "password1234",
        "Password123!",  # symbols do not rescue a common pattern
        "qwertyuiop12",
        "aaaaaaaaaaaa",
        "neuroscan2026",  # the product name
    ],
)
def test_weak_passwords_are_refused(password: str) -> None:
    assert password_problems(password) != []


def test_password_based_on_the_email_is_refused() -> None:
    assert password_problems("sana.shahzad1", email="sana.shahzad@example.com") != []


@pytest.mark.parametrize(
    "password",
    [
        "quiet lantern orbit shelf",  # no symbols or capitals needed
        "tumor-slide-quiet-lamp",
        "correct horse battery staple",
    ],
)
def test_strong_passwords_are_accepted(password: str) -> None:
    assert password_problems(password, email="clinician@example.com") == []


def test_length_limits() -> None:
    assert password_problems("x" * 11) == ["Use at least 12 characters."]
    assert password_problems("x" * 129) == ["Use at most 128 characters."]
    # Over zxcvbn's 72-character limit: only the start is scored, no crash.
    assert password_problems("quiet lantern orbit shelf " * 4) == []
