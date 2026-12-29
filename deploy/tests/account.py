"""One visitor on the running server, for install_test.sh: what the tunnel would send, without the tunnel.

    account.py register|login <email> <password>      exit code 1 when refused

Checks on the way what a browser relies on: secure cookies, HSTS, the session after signing in.
"""

import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookies import SimpleCookie

URL = "http://127.0.0.1:18080"
LAST_EMAIL = "/opt/neuroscan/app/deploy/last_email.sh"
jar: dict[str, str] = {}


def call(
    method: str, path: str, csrf: str = "", body: object = None
) -> tuple[int, object]:
    request = urllib.request.Request(
        URL + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "X-CSRF-Token": csrf,
            "Cookie": "; ".join(f"{k}={v}" for k, v in jar.items()),
            "CF-Connecting-IP": "203.0.113.77",
            "X-Forwarded-For": "198.51.100.1",
        },
    )
    try:
        reply = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as error:
        reply = error
    assert reply.headers.get_all("Strict-Transport-Security") == ["max-age=31536000"], (
        path
    )
    for line in reply.headers.get_all("Set-Cookie") or []:
        assert "secure" in line.lower(), f"{path}: a cookie without Secure"
        jar.update({k: m.value for k, m in SimpleCookie(line).items()})
    text = reply.read()
    return reply.status, json.loads(text) if text else None


def token() -> str:
    return call("GET", "/auth/csrf")[1]["csrf_token"]


def main() -> int:
    action, email, password = sys.argv[1:]
    if action == "register":
        body = {
            "email": email,
            "password": password,
            "role": "clinician",
            "consent": True,
        }
        status, answer = call("POST", "/auth/register", token(), body)
        assert status == 202, answer
        mail = ""
        for _ in range(20):
            mail = subprocess.run(
                ["bash", LAST_EMAIL], check=False, capture_output=True, text=True
            ).stdout
            if "verify-email#token=" in mail:
                break
            time.sleep(1)
        link = re.search(r"(https://\S+)/verify-email#token=(\S+)", mail)
        assert link and link[1] == "https://neuroscanai.space", (
            "no link in the last email"
        )
        status, answer = call("POST", "/auth/verify-email", token(), {"token": link[2]})
        assert status < 300, answer
    status, answer = call(
        "POST", "/auth/login", token(), {"email": email, "password": password}
    )
    if status != 200:
        print("refused:", status, answer)
        return 1
    status, _ = call("GET", "/scans")
    assert status == 200, "signed in, but the session does not work"
    print("signed in")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
