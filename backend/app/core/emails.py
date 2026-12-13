"""Email address normalisation.

Emails are stored and compared in one form only: trimmed and lowercased.
The database enforces the same rule (check constraint + unique index on lower(email)),
so "Alice@Example.com" and "alice@example.com" can never be two accounts.
Format validation happens in the request schemas (email-validator), not here.
"""


def normalize_email(value: str) -> str:
    return value.strip().lower()
