"""Writes settings into a .env file without showing them.

    set_env.py <file> [--new-keys] [--from <file with NAME=value lines>] [NAME ...]

Each NAME is taken from the environment of this process, never from the command line, where other programs
could read it. A name that is not set is left alone. --new-keys makes the secrets, only where the file still
has the example value: running it twice never replaces a key. Everything else in the file stays.
"""

import argparse
import base64
import os
import re
import secrets
from pathlib import Path

PLAIN = re.compile(r"[A-Za-z0-9_./:@%+=,-]*")
EXAMPLE = "change-me"


def quote(value: str) -> str:
    """As python-dotenv and pydantic-settings read it back."""
    if "\n" in value or "\r" in value:
        raise SystemExit("a setting must be one line")
    if "${" in value:
        # The app would read it as the name of another setting, and there is no way to write it otherwise.
        raise SystemExit(
            "a setting cannot contain ${ : make a new password or key without it"
        )
    if PLAIN.fullmatch(value):
        return value
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def put(text: str, name: str, value: str) -> str:
    line = f"{name}={quote(value)}"
    pattern = re.compile(rf"^{re.escape(name)}=.*$", re.MULTILINE)
    if pattern.search(text):
        return pattern.sub(lambda _: line, text, count=1)
    return text.rstrip("\n") + f"\n{line}\n"


def current(text: str, name: str) -> str:
    found = re.search(rf"^{re.escape(name)}=(.*)$", text, re.MULTILINE)
    return found.group(1).strip() if found else ""


def new_keys(text: str) -> str:
    fresh = {
        "SESSION_SECRET": secrets.token_urlsafe(48),
        "MASTER_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "AUDIT_HEAD_KEY": secrets.token_urlsafe(48),
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "REDIS_PASSWORD": secrets.token_hex(24),
    }
    for name, value in fresh.items():
        if EXAMPLE in current(text, name) or not current(text, name):
            text = put(text, name, value)
    database, user = current(text, "POSTGRES_DB"), current(text, "POSTGRES_USER")
    postgres, redis = (
        current(text, "POSTGRES_PASSWORD"),
        current(text, "REDIS_PASSWORD"),
    )
    port = current(text, "POSTGRES_PORT") or "5432"
    text = put(
        text,
        "DATABASE_URL",
        f"postgresql+psycopg://{user}:{postgres}@127.0.0.1:{port}/{database}",
    )
    redis_port = current(text, "REDIS_PORT") or "6379"
    return put(text, "REDIS_URL", f"redis://:{redis}@127.0.0.1:{redis_port}/0")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--new-keys", action="store_true")
    parser.add_argument("--from", dest="source", type=Path)
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    text = args.file.read_text(encoding="utf-8")
    if args.new_keys:
        text = new_keys(text)
    if args.source:
        for line in args.source.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            text = put(text, name, value)
    for name in args.names:
        if name in os.environ:
            text = put(text, name, os.environ[name])
    # Written beside it and renamed, so a stop half-way never leaves half a file.
    part = args.file.with_name(args.file.name + ".part")
    part.unlink(missing_ok=True)
    with open(
        os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
        "w",
        encoding="utf-8",
    ) as f:
        f.write(text)
    if os.name == "posix":
        old = args.file.stat()
        os.chown(part, old.st_uid, old.st_gid)
    os.replace(part, args.file)


if __name__ == "__main__":
    main()
