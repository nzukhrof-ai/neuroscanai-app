# API reference — accounts and sessions (M1)

For whoever builds the frontend (M4) or tests the API by hand. The reasons behind each rule are in
`docs/decisions.md` (D-numbers below). Interactive docs, development only: https://localhost:8443/docs

## Basics

- Base URL in development: `https://localhost:8443` (Caddy, HTTPS). The API itself listens on
  `127.0.0.1:8000` and is not meant to be called directly.
- Request and response bodies are JSON. Unknown fields in a request are refused with 422.
- Emails are stored lowercase; `Sana@Example.com` and `sana@example.com` are the same account.
- Every `fetch` must use `credentials: "include"`: the session lives in cookies, never in JS.

### Cookies (set by the API, D28)

| Cookie | Holds | Readable by the page | Path | Lifetime |
|---|---|---|---|---|
| `__Host-ns_access` | access token (JWT) | no (HttpOnly) | `/` | 15 minutes |
| `__Secure-ns_refresh` | refresh token | no (HttpOnly) | `/auth` | 7 days, never past 30 days after login |
| `__Host-ns_csrf` | CSRF token | yes | `/` | 7 days |

All are `Secure` and `SameSite=Strict`.

### CSRF (D29)

Every `POST`, `PUT`, `PATCH` and `DELETE` must send header `X-CSRF-Token` with the CSRF token,
including register and login. Get it once with `GET /auth/csrf` (it also sets the cookie) and reuse it;
it does not change at login. Without it the reply is 403
`{"detail": "Missing or invalid security token. Reload the page and try again."}`.

### Errors

| Status | Meaning | Body |
|---|---|---|
| 400 | Link invalid, used or expired | `{"detail": "..."}` |
| 401 | Not signed in, wrong password, or session ended | `{"detail": "..."}` |
| 403 | CSRF token missing or wrong; email not confirmed (login) | `{"detail": "..."}` |
| 422 | Input refused (validation, weak password) | `{"detail": [{"loc": [...], "msg": "...", ...}]}` |
| 429 | Too many requests, or account locked; see `Retry-After` header (seconds) | `{"detail": "..."}` |
| 503 | Rate-limit store (Redis) unreachable; try again later | `{"detail": "..."}` |

`detail` strings are written for users and can be shown as they are.

## Endpoints

### `GET /auth/csrf`
Returns `{"csrf_token": "..."}` and sets `__Host-ns_csrf`.

### `POST /auth/register`
Body: `{"email", "password", "role": "clinician" | "researcher" (default clinician), "consent": true}`.
Password: 12 to 128 characters, not common or guessable (D19); no symbol rules. Always 202
`{"message": "Check your email. If the address can be used, we sent a link to it."}`, also when the
email is taken (the owner gets an email instead). Admins cannot self-register. Limits: 10 per hour per IP;
at most 3 account emails per hour per address (silently).

### `POST /auth/verify-email`
Body: `{"token"}` from the link `https://<frontend>/verify-email#token=...`. The token is after `#`:
the page reads `location.hash` and posts it (D23). 200 on success, 400 if invalid, used or expired
(links last 24 hours; a newer link cancels older ones).

### `POST /auth/resend-verification`
Body: `{"email"}`. Always 202 with the same message.

### `POST /auth/login`
Body: `{"email", "password"}`. 200 `{"id", "email", "role"}` and sets the session cookies.
- 401 `Email or password is incorrect.` (same for unknown emails).
- 403 if the email is not confirmed yet (only after a correct password).
- 429 with `Retry-After` while locked.

From the 6th failure in a row each attempt is answered more slowly (up to 30 s); show a waiting
state, do not retry automatically. Locks: after 10 failures (15 minutes), then after every 3 more
(30, then 60 minutes). Success or a password reset clears everything (D21, D26). Limits: 50 per
15 minutes per IP, 20 per 15 minutes per email.

### `POST /auth/refresh`
No body; uses the refresh cookie. 204 with new cookies, or 401 (cookies cleared): sign in again.
**Single flight (D32):** never send two refreshes at once, across tabs too. The first request that gets
401 refreshes; the others wait for it and retry once. A second refresh with the same token looks like
theft and ends the session.

### `GET /auth/me`
200 `{"id", "email", "role"}` or 401.

### `POST /auth/logout`
Ends this session at once and clears the cookies. 204, also when already signed out.

### `POST /auth/logout-all`
Signed in only. Ends every session of the user ("Sign out of all devices"). 204.

### `POST /auth/password-reset/request`
Body: `{"email"}`. Always 202 with the same message. Works while the account is locked.
The link `https://<frontend>/reset-password#token=...` lasts 30 minutes, works once, and a newer link
cancels older ones. Limits: 10 per hour per IP; at most 3 reset emails per hour per address.

### `POST /auth/password-reset/confirm`
Body: `{"token", "password"}`. 200 `{"message": "Password changed. Sign in with your new password."}`:
the password is changed, every session ends (cookies cleared), the lock is cleared, the email counts
as confirmed, and the owner gets a "password changed" email. 400 for a bad link; 422 for a weak
password, and the link stays usable for another try.

### `GET /health`
200 `{"status": "ok"}`.

## Security headers on every response

`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
`Cache-Control: no-store`, `Cross-Origin-Opener-Policy: same-origin`,
`Cross-Origin-Resource-Policy: same-site`, and `Content-Security-Policy: default-src 'none'; ...`
(not on `/docs`). No `Server` or `Via` header. HSTS will be set in production, not on localhost (D35).
