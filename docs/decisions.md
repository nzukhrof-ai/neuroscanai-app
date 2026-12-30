# Decisions log

Short record of choices and why. Newest at the bottom. Format: date, decision, reason, consequence.

## M0 — repository setup (2026-12-13)

**D1. Semgrep instead of CodeQL.**
The repository is private, and CodeQL code scanning on private repositories needs GitHub Advanced Security (paid).
Semgrep runs free in CI with the `p/default`, `p/owasp-top-ten`, `p/python`, `p/typescript` and `p/react` rule sets.
This is a deviation from `SECURITY.md` section 14. Revisit if the repository becomes public or Advanced Security is available.

**D2. uv for Python packages.**
Writes an exact lock file (`backend/uv.lock`), as `SECURITY.md` section 14 requires. Much faster than pip.
Installed for the owner's user only.

**D3. Local HTTPS (Caddy + mkcert) moves to M1.**
Nothing needs HTTPS until login cookies exist (M1). Keeps M0 small.

**D4. ESLint 10, despite peer-dependency warnings.**
`create-next-app` 16.5.1 installs ESLint 10. Three plugins used by `eslint-config-next`
(react, jsx-a11y, import) still declare support only up to ESLint 9, so `npm install` prints warnings.
ESLint 9 is end-of-life, so staying on the supported version is the safer choice. The warnings disappear when those plugins update.

**D5. GitHub Actions pinned to commit SHAs.**
A version tag can be moved to point at different code; a commit SHA cannot. Dependabot updates the pins.

**D6. Development services listen on 127.0.0.1 only.**
Postgres, Redis and Mailpit are not reachable from other devices on the same network. Redis requires a password.

**D7. Telemetry off.**
Next.js telemetry is disabled locally (`npx next telemetry disable`) and in CI. Semgrep runs with `--metrics=off`.
Matches the privacy rule: no analytics or trackers.

**D8. The FastAPI app is built by a factory function.**
`uvicorn app.main:create_app --factory`. Importing the code never reads settings, so tests and CI do not need a `.env`.

**D9. httpx2 for the backend test client.**
Starlette 1.10 deprecates `httpx` in its test client. Pytest treats every warning as an error, so deprecations are fixed straight away.

## M0 fix — CI failures on the first push (2026-12-13)

**D10. 7-day cooldown on new package releases.**
Semgrep flagged missing dependency cooldowns. Dependabot (all four ecosystems) waits 7 days before proposing
a new release, and uv uses `exclude-newer = "7 days"`, so a hijacked or broken release is usually found and
withdrawn before we install it. Consequence: we run versions about a week behind. The minimum versions in
`backend/pyproject.toml` are floors only (the lock pins exact versions); re-locking moved 13 packages back to
their newest release older than 7 days, for example FastAPI 0.168.0 to 0.165.2. pip-audit found no known vulnerabilities in them.
The ruff pre-commit hook is kept at the same version as `uv.lock`.

**D11. Route types generated before type checking.**
`npm run typecheck` runs `next typegen` first. Next.js creates types such as `LayoutProps` during a build, so on a
clean CI machine `tsc` failed; on a laptop it passed only because an old `.next` folder existed.

## After M0 — Dependabot major versions (2026-12-13)

**D12. Dependabot proposes only minor and patch updates; majors are planned by hand.**
The first Dependabot run opened four major-version PRs: PostgreSQL 16 to 18, TypeScript 5 to 7, @types/node 22 to 26
and jsdom 29 to 31. Major versions can break things and need planned work (code changes, a database migration,
matching Node 22 with @types/node 22), so they should not arrive as weekly PRs. `.github/dependabot.yml` now ignores
`semver-major` updates in all four ecosystems, and pins PostgreSQL below 17 explicitly because the stack is decided
on PostgreSQL 16. Those four PRs are closed with a pointer to this entry; the minor/patch group stays open.
Consequence: if a fix for a known vulnerability only ships in a new major version, Dependabot will not propose it
here. pip-audit and npm audit in CI still fail the build for known vulnerabilities, so it will show up there, and
the upgrade is then planned by hand. Majors are reviewed at the start of each milestone.

## M1 commit 1 — database (2026-12-13)

**D13. Hash-chained audit log, created in M1.**
Each entry stores SHA-256 over a canonical JSON of its fields plus the previous entry's hash; the first entry
chains onto 32 zero bytes. A database trigger refuses UPDATE, DELETE and TRUNCATE on `audit_log`, and writers
take a Postgres advisory lock so two requests never chain onto the same entry. Details may only hold flat
values, and keys that look like secrets (password, token, key, secret, cookie, ...) are refused.
Known limit: removing the newest entries leaves a shorter chain that still verifies; anchoring the latest
hash outside the database is planned with the admin page (M7). `actor_user_id` has no foreign key, so
deleting a user never changes audit rows.

**D14. Emails stored lowercase, enforced by the database.**
The model trims and lowercases emails; the database adds a unique index on `lower(email)` and a check
constraint that the stored value is lowercase, so raw SQL cannot bypass the rule either.

**D15. All timestamps are timezone-aware UTC.**
Every datetime column is `timestamp with time zone`, the connection's session time zone is UTC, and code uses
`app.core.time.utcnow()`. Tests check that values read back with a zero UTC offset.

**D16. Local services are addressed as 127.0.0.1, not localhost.**
On Windows, `localhost` resolves to IPv6 `::1` first; Docker publishes the ports on IPv4 `127.0.0.1` only
(D6), so each connection waited about 60 seconds before falling back (measured: 60.10 s vs 0.06 s).
`.env.example` uses 127.0.0.1 for the database, Redis and SMTP. FRONTEND_ORIGIN stays `localhost`
because that is the address the browser uses.

**D17. Tests run against a real PostgreSQL, in a separate `_test` database.**
SQLite would hide PostgreSQL behaviour the app relies on (JSONB, triggers, advisory locks, expression indexes).
The test database is rebuilt from the real migrations on every run, each test is rolled back, and the
suite refuses any database whose name does not end in `_test`.

## M1 commit 2 — accounts (2026-12-13)

**D18. Argon2id with m = 64 MiB, t = 2, p = 1.**
Above the OWASP minimum (m = 19 MiB, t = 2, p = 1). Measured on the owner's laptop: about 220 ms per check
(19 MiB/t=2: 69 ms; 64 MiB/t=3: 383 ms). Salt 16 bytes, hash 32 bytes. At most 4 hashes run at once
(256 MiB), so a burst of sign-ins cannot exhaust memory. Passwords are Unicode-normalised (NFKC) first.
A hash with older, weaker parameters is replaced at the next successful sign-in.

**D19. "Common password" means a zxcvbn score below 3.**
SECURITY.md asks to reject the most common passwords. zxcvbn (Dropbox's estimator, with its own lists of
common passwords, names and keyboard patterns) is stricter than a plain list and also catches variations
("Password123!") and passwords built from the email or the product name. No symbols or capitals are forced.
Length 12 to 128. zxcvbn refuses input over 72 characters, so only the first 72 are scored. The same
library can drive the strength meter in the frontend (M4).

**D20. Rate limit numbers.**
Fixed windows in Redis. Per IP: register 10/hour, resend link 10/hour, confirm email 30/15 min, sign in
50/15 min. Per email (stored as SHA-256, never the address): sign in 20/15 min, and account emails
3/hour applied silently (the reply does not change; extra emails are just not sent), so the forms cannot
flood someone's inbox. If Redis is unreachable, these endpoints answer 503 instead of running unlimited.

**D21. Lockout without revealing which emails exist.** (What happens after a lock ends was changed by D26.)
Accounts: failures counted in `users.failed_login_count`; from the 6th attempt each one waits 1, 2, 4, 8,
16, then 30 s before the password is checked (the wait comes first, so a right password is not answered
faster); at 10 the account locks for 15 minutes and the owner gets one email. Only a successful sign-in
(or, from commit 4, a password reset) clears the counter, so after the lock each further wrong password
locks again: one guess per 15 minutes. Emails without an account get the same treatment, counted in
Redis for 24 hours, plus a dummy Argon2 check, so status, text, wait and timing are the same
(tested by running 12 attempts against both and comparing). Known limit: the Redis count for an unknown
email is forgotten after 24 hours without failures, while an account's count is not.
The wait is non-blocking (async), so it does not tie up a worker thread.

**D22. Client IP from X-Forwarded-For only behind a trusted proxy.**
`TRUSTED_PROXIES` lists the proxies (empty by default: trust none). Behind one, the rightmost address
that is not a trusted proxy is the client; anything further left was written by the client.
Uvicorn runs with `--no-proxy-headers`, because by default it trusts 127.0.0.1 and would rewrite the
address before the app sees it.

**D23. Email links carry the token after "#".**
`/verify-email#token=...`: browsers never send the fragment to a server, so the token stays out of
server logs and Referer headers. The frontend page (M4) reads it and posts it. Tokens are 256-bit random,
stored as SHA-256, single use; a new confirm link cancels older unused ones. Confirm links last 24 hours.

**D24. Emails are sent after the response, also on error replies.**
Sending time then never shows in the response time. FastAPI drops background tasks when a route raises,
which silently lost the "account locked" email (found by a test); sign-in errors are therefore returned
as responses, not raised. SMTP has a 10 s timeout and no TLS, which is fine for Mailpit; a real mail
server needs STARTTLS, to be added before deployment.

**D25. Order of work within M1 adjusted.**
Sign-in in commit 2 checks the password only; session cookies arrive in commit 3. The Redis service in CI
was planned for commit 4 but is added now, because the commit 2 tests need it.

## M1 commit 3 — sessions (2026-12-13)

**D26. Escalating lockout (owner's request; replaces the "one guess per 15 minutes" rule of D21).**
The first lock still comes after 10 failed sign-ins and lasts 15 minutes. After a lock ends, 3 more wrong
passwords lock the account again: 30 minutes the second time, 60 minutes the third time and every time
after that. So locks happen at 10, 13, 16, 19, ... failures. A successful sign-in or a password reset
clears the count and any lock. Worked out from `failed_login_count` alone, so no new column is needed.
The same schedule applies to emails without an account (Redis), and a test compares both across a re-lock.
The owner is emailed at every lock (before: only the first): locks are at least 15 minutes apart, and a
continuing attack is worth knowing about (confirmed by the owner). Attempts while locked are refused without a password check and
do not count. Each lock is in the audit log with its length in minutes.

**D27. Session design.**
Access token: JWT, HS256 only (the algorithm is pinned; "none", HS384, HS512 and the rest are refused),
15 minutes, with issuer, audience, type, subject, session id and expiry all required. Refresh token: 256-bit
random, stored as SHA-256, 7 days from its issue, single use: every refresh marks it used and issues a new
one in the same session ("family"). A used token presented again means a copy exists, so the whole family is
revoked and the reuse is audited; other sessions of the same user are not touched. There is no grace window,
so the frontend (M4) must never run two refreshes at once. Every request that needs a signed-in user also
checks in the database that the session is still active, so logout takes effect immediately instead of
after up to 15 minutes; the cost is one indexed query per request. Logout works with the refresh cookie or,
failing that, the access cookie. Routine refreshes are not audited (one entry per user every 15 minutes
would bury the events that matter); logins, logouts and reuse are. (Sessions now also end after at most
30 days, see D31.)

**D28. Cookies.**
`__Host-ns_access` (path /) and `__Secure-ns_refresh` (path /auth, the only place it is needed) are
HttpOnly, Secure and SameSite=Strict. The `__Host-` prefix makes the browser refuse the cookie unless it is
Secure, has path / and no domain, so no subdomain can set or overwrite it. Tokens never appear in a response
body. Browsers treat http://localhost as secure, so the Secure cookies work in development; tests use https.

**D29. CSRF: signed double-submit on every POST, PUT, PATCH and DELETE.**
`GET /auth/csrf` gives a token "random.HMAC(random)", also set as the readable cookie `__Host-ns_csrf`;
the page sends it back in `X-CSRF-Token`. Header and cookie must match and the signature must be ours, so
a planted cookie fails too. This includes register and login (login CSRF). The token is not tied to the
session and is not changed at login: with the signature and the `__Host-` prefix, changing it would add
nothing, and it would leave an open page holding a stale token. The check runs inside the CORS middleware,
so a refusal still carries CORS headers and the page can show the message.

**D30. SESSION_SECRET.**
One secret from `.env` (at least 32 characters; the app refuses to start with the `.env.example` value).
Separate keys for access tokens and CSRF tokens are derived from it with HMAC and different labels.
Changing it invalidates access and CSRF tokens; refresh tokens are random database values and keep working.
Tests read only the database and Redis addresses from `.env`, so they do not need the real secret.

## After M1 commit 3 — owner's follow-ups (2026-12-13)

**D31. Sessions end 30 days after login, however active (owner's request).**
Before, a session that refreshed at least once a week could last forever. Now each new refresh token expires
at whichever comes first: 7 days after it is issued, or 30 days after the login that started the session
(the session's first token). A refresh past the 30 days is refused, and the "is this session active" check
also requires an unexpired token, so the access token stops at the limit instead of up to 15 minutes later.
The refresh cookie's lifetime follows its token. No new column: the start is the family's earliest
`created_at`. A new login starts a new 30 days.

**D32. Single-flight refresh is a frontend requirement (M4).**
Because reuse detection has no grace window (D27), two refreshes sent at the same moment would look like
theft and sign the user out. The M4 frontend must run at most one refresh at a time and let other requests
wait for its result. Listed under M4 requirements in `docs/progress.md`.

## M1 commit 4 — password reset, HTTPS, docs (2026-12-13)

**D33. Password reset.**
Request: same 202 reply for every email; a reset email only for existing accounts, at most 3 per hour per
address (silently) and 10 requests per hour per IP. Works while locked (agreed answer 3 of the M1 plan).
Link: 256-bit token after "#" (D23), stored as SHA-256, single use, 30 minutes, a newer link cancels older
ones. Completing it, in one transaction: new Argon2id hash, `password_changed_at`, failed count and lock
cleared (D26), every session revoked, email marked confirmed if it was not (only the owner of the address
could open the link), audit entry, and a "your password was changed" email to the owner. The new password
must pass the same rules as at registration, checked against the account's email; a refused password
does not use up the link.

**D34. Caddy in Docker in front of the API on the host.**
Caddy 2.11.9 runs in docker-compose and forwards to the API through `host.docker.internal:8000`; the API
keeps listening on 127.0.0.1 only, so it is never reachable from the network. Measured on the owner's
laptop with a throwaway echo app: Docker Desktop delivers Caddy's connections to the API from 127.0.0.1,
so `TRUSTED_PROXIES=127.0.0.1`; Caddy drops any X-Forwarded-For the browser sends and writes its own.
TLS 1.2 and 1.3 only (TLS 1.1 refused, tested with curl). HTTP/3 is off because its UDP port is not
published. The `Server` and `Via` headers are removed, and uvicorn runs with `--no-server-header`, so no
response names the software (checked end to end through Caddy).
Development-only limits: Docker's port forwarding hides the browser's address, so every visitor appears
as the Docker gateway (172.17.0.1) and per-IP limits are shared on one laptop; and a program on the same
computer could call 127.0.0.1:8000 directly with its own X-Forwarded-For. Both are acceptable on a
development laptop and must be revisited for any deployment.
mkcert is installed by the owner (system-wide software that also changes the computer's trusted
certificates; CLAUDE.md asks for that to be the owner's step). The certificate lives in `certs/`, which
`.gitignore` and gitleaks keep out of git.

**D35. No HSTS on localhost.**
HSTS applies to a host name on every port. Sent from https://localhost:8443 it would make the browser
force HTTPS on http://localhost:3000 (the Next.js dev server) too, and it is hard to undo in a browser.
It goes into the production configuration instead (M8 hardening).

**D36. Security headers on API responses.**
Set by the app (so tests cover them) on every response, refusals included: nosniff, `X-Frame-Options:
DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` (auth replies must never be cached),
COOP same-origin, CORP same-site, and a CSP that allows nothing (`default-src 'none'`), since the API
only returns JSON. The development `/docs` page loads scripts from a CDN, so it gets no CSP; it does not
exist in production. The page CSP with nonces belongs to the frontend (M4).

## M2 commit 2 — database and field encryption (2026-12-13)

**D37. Gitleaks job gets `pull-requests: read`.**
On pull requests the gitleaks action lists the PR's commits through the GitHub API; with only
`contents: read` it failed with 403 "Resource not accessible by integration" (PR #6). Job-level
permissions replace the workflow-level ones, so `contents: read` is repeated there.

**D38. Field encryption with MASTER_KEY.**
TOTP secrets are encrypted in the database with AES-256-GCM (SECURITY.md section 9, `cryptography`).
`MASTER_KEY` (32 random bytes, base64, in `.env`) is never used directly: HKDF-SHA256 derives a key
per purpose ("field-encryption v1" now, file keys in M3). Each value is version byte, 12-byte random
nonce, ciphertext and tag, and is bound to its place ("users.totp_secret:<user id>") as GCM associated
data, so a value copied to another row fails like a tampered one. The app refuses to start without a
valid key or with the example value. The version byte leaves room for the key rotation script (M3).
Losing the key loses what it encrypted: the owner backs it up outside the repository.

**D39. Schema for 2FA and Google (migration 0002).**
On `users`: encrypted TOTP secret, `totp_enabled_at` (a secret without it is an unconfirmed setup)
and `totp_last_step` (replay protection). `recovery_codes`: SHA-256 of each code, single use. Codes
have 80 random bits, so a fast hash is enough: they cannot be guessed from a list, and 2^80 tries is
out of reach. `external_identities`: provider and the provider's fixed account id ("sub"); one
Google account per user and one user per Google account (unique constraints). `password_hash` is now
optional for Google-only accounts; signing in with a password to such an account does the dummy Argon2
check and counts as a wrong password, so it looks like any other failure. Check constraints: an
enabled app needs a secret, and an admin must have the app on (the database refuses otherwise).

## M2 commit 3 — authenticator app (2026-12-13)

**D40. TOTP settings.**
RFC 6238 defaults every app supports: SHA-1, 6 digits, 30-second steps, 160-bit secret (pyotp). One
step either side is accepted (clock drift). The last accepted step is stored and that step and older
ones are refused, so a code cannot be used twice, also not in two parallel requests (the user row is
locked while a code is checked). The QR code is drawn by the frontend from the `otpauth://` link (M4);
the API does not render images. The secret is encrypted with D38.

**D41. Sign-in in two steps; wrong codes count toward the lockout (owner's answer).**
A correct password for an account with 2FA returns 202 "code required" and a challenge: 256-bit random
value in an HttpOnly `__Host-` cookie, only its SHA-256 in Redis, for 5 minutes. It records the user and
the time the password was last changed, so a password reset in between cancels it. A wrong code
counts in `failed_login_count` exactly like a wrong password (same delay and locks, D26), and a correct
password alone no longer clears that count when 2FA is on: otherwise someone who knows the password
could reset it between code guesses. Only a completed sign-in clears it. After 5 wrong codes the
challenge ends and the password is needed again. With the lockout this leaves an attacker who has the
password about 10 code guesses before a 15-minute lock, then 3 per 30 or 60 minutes, against 1 in
333,333 odds per guess (3 valid codes in a million).

**D42. Changing 2FA settings needs the password again and a current code.**
Turning it off and making new recovery codes ask for the password and a code (a recovery code works),
so a stolen session cookie alone cannot weaken the account. Wrong answers count toward the lockout.
Turning it on asks for the password; the confirming code is not counted (the secret was just made for
this session). Turning it on or off ends the user's other sessions and sends an email. Accounts
without a password must have signed in within the last 10 minutes instead (re-authentication by
recent sign-in). Admins cannot turn it off (API refusal and database check, D39).

**D43. Recovery codes.**
Ten codes of 16 characters from Crockford's base32 alphabet (no I, L, O, U), 80 bits each, shown as
XXXX-XXXX-XXXX-XXXX, returned once, stored as SHA-256 (D39), single use. Case, spaces and hyphens are
ignored when typed. Using one emails the owner with the number left. New codes replace all old ones.

**D44. Admins are made from the command line.**
No admin page until M7, and no self-registration of admins. `python -m app.cli set-role` promotes a
confirmed account that already has 2FA on; `reset-2fa` turns 2FA off for someone who lost their phone
and codes, and ends their sessions. An admin is changed to another role first. Both are audited
(actor "command_line") and email the account owner. Checking who is asking is the owner's job.

## M2 commit 4 — Sign in with Google (2026-12-13)

**D45. Libraries: Authlib's PKCE helper and joserfc for the ID token.**
SECURITY.md names Authlib. Authlib 1.9 marks its own `authlib.jose` module deprecated in favour of
`joserfc`, the same project's JOSE library, so the ID token is checked with joserfc and Authlib
supplies the PKCE (S256) helper. Calls to Google use `httpx2` (already locked; now a runtime
dependency) with a 10-second timeout, no redirects followed. Google's fixed endpoints are used, no
discovery request. Google's signing keys are cached for an hour and fetched again once when a token
names an unknown key (rotation). Google's access and refresh tokens are never stored.

**D46. Checks on the sign-in itself.**
State (256 bits) is single use and kept in Redis for 10 minutes under its SHA-256, together with the
nonce, the PKCE verifier and the hash of a random browser-binding value in an HttpOnly `__Host-`
cookie. The callback needs both, so a sign-in cannot be finished in another browser (login CSRF); the
code is not even exchanged otherwise. That cookie must be SameSite=Lax: Google returns the browser
with a cross-site navigation, which carries no Strict cookies. ID token: RS256 only, Google's keys,
issuer, audience, azp, expiry and issue time (60 s leeway), nonce. Every failure sends the browser to
`/sign-in?error=<fixed code>`; nothing from Google is shown, and only the error class is logged.

**D47. Which account (owner's answers).**
The Google account id ("sub") finds the account, never the email, because Google addresses can change.
Not linked yet: Google must say the email is verified. If an account with that email exists, Google is
linked only after that account's password is entered once; a wrong password counts toward the lockout
and the owner gets an email when linking succeeds. This also blocks the "pre-registered account" trick:
someone who registered the address first (never confirmed) cannot gain access through Google, and the
real owner uses password reset, which replaces that password. No account: a "finish sign-up" step
collects consent and the role, and only then is the account created (verified, no password). An
account already linked to another Google account is refused.

**D48. Google sign-in and the lockout, and 2FA.**
Google sign-in to an account without 2FA works while password sign-in is locked, and clears the
failure count like any completed sign-in: the lock stops password guessing, and Google is a separate
proof of identity. With 2FA on, Google counts as the password step only: the code step follows, and it
refuses while the account is locked.

## After M2 — permissions in one place (2026-12-13)

**D49. From M3 on, all permission checks live in one central module (owner's request).**
Who may upload, view, download or delete a scan, mask, report or other user data is decided by one
backend module. Endpoints call it and never compare roles themselves. The owner check from SECURITY.md
section 5 (filter by owner, 404 for another user's data) stays in the database queries; the central
module adds the role rules. Reason: account tiers are planned for later (demo/student, researcher,
clinician with admin approval, admin; see "Later improvements" in `docs/progress.md`). With the rules in
one place, adding the tiers changes only that module and its tests, not every endpoint.

## M3 plan review — owner's answers (2026-12-13)

**D50. The raw upload waits in an encrypted quarantine.**
SECURITY.md section 8 asks for DICOM de-identification "before anything is stored", and also that files
are parsed only in the worker, never in the web process. The worker can only clean a file that has been
stored somewhere first, so both cannot hold literally. Agreed reading: the raw upload is stored only
encrypted (D52) as a "quarantine" file that is never served, and deleted as soon as the worker has
finished with it; a cleanup removes any quarantine file older than 1 hour. No plaintext copy is ever
written to disk: the upload is encrypted chunk by chunk while it arrives (no multipart form upload,
which would spool the file to a plaintext temp file).

**D51. Cleaned scans are stored as NIfTI volumes built from an allowlist; images are re-encoded.**
A DICOM series becomes one NIfTI volume that keeps only an allowlist of fields (geometry, spacing,
modality, pixels). Names, IDs, dates, institution, private tags and UIDs cannot survive, which is
stricter than the PS3.15 Basic Profile requires. NIfTI uploads get their text fields and header
extensions cleared (extensions can hold a whole DICOM header). PNG and JPEG are re-encoded from
their pixels only, so EXIF and all other metadata are dropped. Original file names are never stored
or logged (they often contain the patient's name).

**D52. File encryption format.**
Envelope encryption as SECURITY.md section 9 asks: each file has its own random 256-bit data key; the
database keeps it only wrapped by a key derived from MASTER_KEY with HKDF (label "file-key-wrap v1",
separate from the field-encryption key of D38) and bound to the file id. Files are AES-256-GCM in
1 MiB chunks (the STREAM construction): each chunk's nonce holds a random per-file prefix, the chunk
number and a last-chunk flag, and the file header (with the file id) is checked with every chunk. So
changed, reordered, cut-off, extended and swapped files are all refused, and large files are never
held in memory whole. Files are named by random id only. Deleting the database row deletes the only
copy of the data key, so a leftover copy of the file cannot be read.

**D53. Master key rotation moves out of M3 (owner's change).**
SECURITY.md section 9 and D38 planned a rotation script for M3. Security features are frozen for M3,
so it is listed under "Later improvements" in `docs/progress.md`. The format leaves room for it: every
wrapped key and encrypted field starts with a version byte.

**D54. The worker runs on the host for now (owner's answer).**
The time limit on parsing works everywhere (the child process is killed). The memory limit uses
`RLIMIT_AS`, which only exists on Linux: it is enforced in CI and in any Linux deployment, not on the
owner's Windows laptop, and its test is skipped on Windows with that reason. Running the worker in
Docker (Linux) is listed under "Later improvements" for the open-house packaging.

**D55. Facts card for "no tumor" and "not a brain MRI" (owner's answer; CLAUDE.md updated).**
No tumor: `tumor_type.label` is `no_tumor`; `hemisphere`, `volume_ml` and `mask_file` are null and
`regions` is empty. Not a brain MRI: the scan is rejected and every field after `is_brain_mri` is null.
The "uncertain" threshold (0.70) is a setting, not a constant.

## M3 commit 1 — permissions, tables, file storage (2026-12-13)

**D56. Shape of the permission module.**
`app/core/permissions.py` has a list of actions (upload, view, download, delete a scan) and, per action,
the roles allowed; `require(user, action)` raises, an action missing from the table is refused for
everyone, and an unconfirmed account may do nothing. Today every role may act on its own scans, and on
nothing else. A test reads the source of `app/` and fails if any module other than the account modules
(sign-up role choice, "admins need 2FA", the admin command line) looks at a user's role.

**D57. One pipeline status on the scan; analyses hold only results.**
`scans.status` is queued, processing, done, failed or rejected, with a fixed `error_code` exactly when
failed or rejected and `finished_at` exactly when finished (database check constraints). `analyses`
holds the facts card (JSONB) and the model name, in its own table so a scan can be analysed again later
(real models, Phase 3) without losing the earlier result. `stored_files` keeps `owner_id` as well as
`scan_id`, so deleting a user removes every wrapped key directly (ON DELETE CASCADE).

## M3 commit 2 — upload endpoint (2026-12-13)

**D58. Uploads are a raw request body, read by a worker thread.**
`POST /scans` takes the file as the body with `Content-Type: application/octet-stream`; anything else
gets 415. A multipart form would be spooled by the framework to a plaintext temp file, and would carry
a file name we do not want. The upload code is synchronous (encryption, disk and database work) and
runs in a thread, fetching each chunk from the request stream on the event loop as it goes, so one
large upload never blocks other requests. Each upload in progress holds one thread of the pool (40 by
default); acceptable for development and the open house, to revisit for any real deployment.

**D59. Order of checks, and the limit checked twice.**
Before the body is read: permission, rate limits (20 an hour per account, 60 per IP), a declared
`Content-Length` over 500 MB, and the active-scan limit. After the first 352 bytes: the real type, which
sets the limit (20 MB for PNG/JPEG, 500 MB otherwise; MB = 1024 x 1024 bytes); the upload stops as soon
as it passes the limit and the partial file is deleted. After the last byte, with the user row locked
(`SELECT ... FOR UPDATE`), the active-scan limit is checked again, because two parallel uploads can
both pass the first check; the lock is held only for the final insert, never during the upload. A
gzip is accepted as NIfTI and a zip as a DICOM series at this point; the worker refuses them if their
content is something else.

**D60. Queue failures do not lose an upload.**
The scan and its quarantine file are committed first, then the job (only the scan id, as JSON) is
pushed to Redis. If that push fails, the upload is still accepted: the scan is queued in the database,
and the worker's sweep (commit 3) queues scans that have waited too long.

**D61. Caddy limits `/scans` bodies to 510 MiB.**
A little above the API's 500 MiB, so the API's own message ("File is larger than 500 MB") is what the
user sees. Written in MiB because Caddy reads "MB" as 1,000,000 bytes, which would be below the API's
limit. Other paths are unchanged.

## M3 commit 3 — worker and safe parsing (2026-12-14)

**D62. The parsing child gets bytes in, bytes out, and nothing else.**
The worker decrypts the quarantine file into memory and writes it to the stdin of a new Python
process (`python -E -s -m app.worker.child <format>`, fixed argument list, no shell). The child
answers on stdout with a small JSON report and the clean file (`app/worker/protocol.py`); the
parent checks that answer as untrusted input (capped header, strict model, exact lengths, JSON
only, nothing unpickled). The child has no database connection, no keys, and an environment with
only what Python needs to start: MASTER_KEY, SESSION_SECRET, DATABASE_URL, REDIS_URL and every
other secret stay with the parent (tested). Its stderr is discarded, since it could echo parts of
the file. Time limit 30 s for PNG/JPEG and 180 s otherwise; on Linux also RLIMIT_AS 3 GB and no
core dumps (a core dump would write the plaintext scan to disk). The plaintext never touches disk.

**D63. What a parser accepts.**
DICOM: single-frame, uncompressed, greyscale MR only; one file (2D) or one series (3D). Multi-frame
(enhanced) and compressed DICOM are refused with a clear message for now (they need extra decoder
libraries and more geometry code). Modality other than MR is rejected as "not an MRI". A zip must
hold one series; other files in it (README, `__MACOSX`, DICOMDIR without images) are skipped.
Slices are ordered by their position along the slice normal, never by file name or order, and must
be evenly spaced (10 % tolerance) with the same size, orientation and pixel spacing. Pixels get
RescaleSlope/Intercept; MONOCHROME1 is turned round. NIfTI: single-file NIfTI-1 or NIfTI-2; 2D, 3D,
or 4D with one time point. The shape is checked from the header before any voxel is read.
PNG/JPEG: the size is checked from the header before decoding; Pillow may only use the decoder the
magic bytes chose. Every volume is stored as float32 NIfTI-1 in the closest RAS+ orientation.

**D64. Stored image formats.**
PNG and JPEG uploads are stored as a new greyscale PNG; everything else as `.nii.gz`. The format
follows from `scans.upload_format` alone, so no column was added.

**D65. Rejected or failed: fixed codes with user texts.**
`app/worker/errors.py` lists every code; "rejected" codes need a different upload, "failed" codes
mean processing went wrong. Every code has a user-facing text (tested), and an unknown code shows a
general text. The audit entry `scan.finished` records status and code, never anything from the file.

**D66. Jobs and housekeeping.**
The worker takes one job at a time (Redis `BRPOP`) and claims the scan in the database (queued ->
processing in one UPDATE), so a duplicate job does nothing and several workers can run. The result is
written only if the scan is still "processing" (row locked). Every minute a sweep marks scans that
have been "processing" for more than 10 minutes as interrupted, scans queued for more than 1 hour as
expired (deleting their quarantine file, D50), queues again scans queued for more than 2 minutes whose
job is missing from Redis (D60), and deletes encrypted files older than 1 hour that have no database
row, and unfinished `.part` files.

**D67. mypy and nibabel.**
nibabel types only part of its API. `untyped_calls_exclude = ["nibabel"]` lets strict mypy accept
calls into it, instead of a `type: ignore` on each call.

## M3 commit 4 — mock inference and the facts card (2026-12-14)

**D68. The analyzer runs inside the sandboxed child, after cleaning.**
The pixels come from an untrusted upload, so they are analysed where they were parsed: in the
child process with the time and memory limits and no secrets (D62). The child is now started as
`app.worker.child <format> <analyzer>`; the analyzer name comes from a fixed list and the child
refuses any other. It sends back the clean image, a small strict "finding" and, with a tumor, the
mask. The parent never decodes an image or a mask; it only checks the finding and stores bytes.
The same answer comes out in and out of the sandbox (tested). For the real models (Phase 3) the
time and memory limits will need to be measured again, since a neural network is far heavier
than the mock.

**D69. The facts card in code: strict, closed, and built in one place.**
`app/inference/contract.py`. A `Finding` (what an analyzer says) and a `FactsCard` (what is stored
and returned) are both strict pydantic models: no type coercion ("true" is not a boolean), unknown
fields refused, every card key always present. Labels, hemispheres and regions are fixed lists
(12 regions), so no free text can reach the report-writing LLM later (SECURITY.md section 13).
`build_facts_card` is the only producer and applies the rules that do not depend on the model;
the card also checks the same rules itself, so an inconsistent card cannot be made by any route.
A finding that breaks the contract (a tumor without a mask, a mask without a tumor, a 3D tumor
without a volume, a different model's answer) fails the scan with the new failure code
`analysis_failed` and nothing is kept. The card is checked again when it is read back:
PostgreSQL's `jsonb` does not keep key order, so `GET /scans/{id}` returns it through the model,
in the order of CLAUDE.md and with a typed schema for the frontend.

**D70. How the CLAUDE.md rules are read.** (The first point was settled by the owner on 2026-12-14,
see "M4 start" below.)
- 2D: `hemisphere` is `cannot_verify` for every 2D image, also a single DICOM slice. CLAUDE.md
  names JPG/PNG only; a single slice does have an orientation, but one slice is a weak basis for
  a side, and one rule is simpler to check. `regions` stay allowed on 2D images (CLAUDE.md does
  not forbid them), though a lobe on an unoriented image is just as hard to verify.
- `uncertain` applies to `no_tumor` too: a low-confidence "no tumor" is as much in need of review.
- Not a brain MRI: status `rejected`, code `not_brain_mri`; the clean image is not kept (like
  every rejection), the card is (it holds nothing identifying, and shows which model refused).
- `uncertain` is decided when the scan is analysed and stored in the card. Changing
  `UNCERTAIN_THRESHOLD` (new setting, between 0 and 1, default 0.70) does not relabel earlier
  results.

**D71. The mock analyzer `mock-1`.**
Deterministic: every choice comes from a SHA-256 of the pixels (sampled on a grid above a million
values, so a 500 MB volume is not copied to hash it). Safety gate: an image without any contrast
(every pixel the same) is "not a brain MRI". Label: one of the four, evenly; confidence 0.55 to
0.98, so about a third fall below 0.70. Mask: an ellipsoid (12 % of each side) in the left or
right half, in the middle for pituitary. Hemisphere and volume are measured from that mask
(centre of mass along the left-right axis, 5 % band for midline; voxel count times voxel volume),
so the card always agrees with the segmentation, as the report check (CGVM, Phase 3) will need
from the real models. Regions: one lobe, or the sellar region for pituitary. Its answers mean
nothing medically.

**D72. Masks.**
NIfTI-1, uint8 with values 0 and 1, never empty, written from scratch like the clean image, on
exactly its grid: same shape and affine (RAS+) for volumes; for PNG/JPEG the axes are (row,
column, 1) of the stored PNG with an identity affine. Encrypted with its own data key (D52), kind
`mask`. The card's `mask_file` is `masks/<stored file id>.nii.gz`: a reference to the
`stored_files` row, never a path (files on disk have random names). The id is chosen before
anything is stored (`FileStore.create(file_id=...)`), so the whole card is checked first and
image, mask, card and the end of the scan are committed in one transaction.

**D73. Inference code lives in `backend/app/inference`, not in `ml/`.**
`ml/README.md` planned the mock wrappers in `ml/`. The worker has to import the analyzer, and the
backend is its own uv project; importing from a folder outside it would need path tricks or a
second package. `ml/` keeps training notes and export steps for Phase 3; weights stay out of git.

## M4 start — owner's answer on D70 (2026-12-14)

**D74. No location claims on any 2D image.**
For every 2D image, a single DICOM slice included, `hemisphere` is `cannot_verify` and `regions` is
`[]`. A single slice does have an orientation, but one slice is a weak basis for a side or a lobe, and
the report check (CGVM) could not verify such a claim against it. `build_facts_card` drops whatever the
model reported, the card refuses a 2D card with a side or a region, and the mock no longer reports
them for 2D. CLAUDE.md and `docs/api.md` updated. The report-writing LLM will therefore see no
location at all for 2D images, so the report says nothing about where the tumor is.

## M4 commit 1 — one address, page security, design tokens (2026-12-15)

**D75. Frontend and API on one address through Caddy (owner's answer).**
Before, the frontend ran on `http://localhost:3000` and the API on `https://localhost:8443`.
Browsers that count the scheme as part of the site (Chrome does) treat those as two sites, so the
SameSite=Strict session cookies would not have been sent from the page to the API. Now Caddy serves
both on `https://localhost:8443`: `/auth`, `/auth/*`, `/scans`, `/scans/*`, `/health`, `/docs`,
`/docs/*` and `/openapi.json` go to the API, everything else to Next.js on `127.0.0.1:3000` (the
dev server listens there only). No CORS is involved, the page uses relative URLs, and
`NEXT_PUBLIC_API_URL` is removed. `FRONTEND_ORIGIN` becomes `https://localhost:8443`, so email links
and Google's return pages arrive at the frontend; the Google redirect URI does not change. Rule:
frontend pages never start with those prefixes (results pages in M5 will be `/analyses/<id>`).
Checked live through Caddy: page 200 with its headers, `/health` and `/auth/csrf` from the API.

**D76. Content-Security-Policy with a nonce per request; every page rendered per request.**
`proxy.ts` makes 128 random bits per page request and sends `script-src 'self' 'nonce-...'
'strict-dynamic'`, `style-src 'self' 'nonce-...'`, `connect-src 'self'`, `frame-ancestors 'none'`,
`object-src 'none'`, `base-uri 'none'`, no other site anywhere. Next.js puts the nonce on its own
scripts (checked live: 9 of 9). Nonces need per-request rendering, which Cache Components and
Partial Prerendering cannot do (Next.js's own CSP guide), so `cacheComponents` and
`partialPrefetching` are turned off. Two allowances: `style-src-attr 'unsafe-inline'`, because
`style=""` attributes cannot carry a nonce (they cannot run code, and React escapes their values;
needed for things like a confidence bar's width); and in `next dev` only, `'unsafe-eval'` and inline
styles, which the development server needs. The other SECURITY.md section 7 headers (nosniff,
X-Frame-Options DENY, Referrer-Policy no-referrer, Permissions-Policy, COOP, CORP) come from
`next.config.ts`. Still no HSTS on localhost (D35).

**D77. Theme without a script: a cookie and CSS.**
Light, dark or follow the system. The choice is kept in `__Host-ns_theme` ("light" or "dark",
Secure, SameSite=Strict; no cookie = system), which the root layout reads to render
`<html data-theme>`. Following the system is done in CSS (`prefers-color-scheme`). The usual
approach (the `next-themes` package) needs an inline script before the page paints, which the
strict policy would have to allow; so `next-themes` is not used, unlike the M4 plan said. All
colours are CSS variables; a test keeps the two copies of the dark values equal.

**D78. Base components written in the shadcn/ui style by hand.**
Button, input, label, checkbox, radio group, alert, dropdown menu, dialog and separator, on the
`radix-ui` primitives with `class-variance-authority`, `clsx` and `tailwind-merge`, styled to
DESIGN.md (1px borders, 6px and 4px corners, one accent, shadows only on menus and dialogs).
Written by hand instead of with the shadcn command line, which installs the newest releases and
would skip the 7-day wait (D10). Inter comes from `@fontsource-variable/inter` (upright weights only,
served from our own address). Packages installed with `npm install --before=<7 days ago>`.

## M4 commit 2 — API client and session (2026-12-15)

**D79. Single-flight refresh: a lock across tabs plus "refreshed since I sent?".**
Every call goes through `lib/api/client.ts`. A request that gets 401 takes the browser lock
`ns-auth-refresh` (navigator.locks, shared by every tab of the site). Holding it, it reads the time
of the last successful refresh from localStorage (a time only, never a token). If that is later
than the moment the request was sent, another request or tab has already refreshed: the request
is simply sent again. Otherwise it sends the one refresh and records the time. Refreshes therefore
never overlap, each carries the newest refresh cookie, and a burst of 401s costs one refresh.
The request is retried once; a second 401 means the session ended. Without navigator.locks
(old browsers) the lock is per tab, and the time check still prevents most repeats. Calls where
401 means a wrong password or code or an expired step (sign-in, code step, Google link and sign-up,
register, links, reset) never refresh. Tested against a fake API that ends the session on reuse
like the real one: five parallel requests, and four across two tabs, send exactly one refresh; a
control test without the shared lock shows the fake does catch the double refresh.

**D80. CSRF token in memory, fetched once.**
The token comes from `GET /auth/csrf` on the first unsafe call and is kept in memory (not read
from the cookie). It goes on every POST, PUT, PATCH and DELETE, the refresh included. If the API
refuses it with its CSRF message, a new one is fetched and the call is sent once more.

**D81. Session state in the browser, shared between tabs.**
`SessionProvider` asks `GET /auth/me` on load: signed in, signed out, or "unavailable" (server
unreachable or 503, shown with a retry instead of a sign-in redirect, so an outage does not look
like a sign-out). When a signed-in call finds the session ended, the page goes to
`/sign-in?next=<page>&reason=session_ended`. Signing out (here or everywhere) calls the API first,
then tells the other tabs over a BroadcastChannel; signing in tells them to reload. `next` is
accepted only as a path on this site that is not an API path (`lib/navigation/safe-next.ts`), so
the sign-in page cannot be used to send people elsewhere.

## M4 commit 3 — app frame (2026-12-15)

**D82. One route group for signed-in pages; role checks in one frontend file.**
Every signed-in page lives in `app/(app)/`, whose layout wraps it in `RequireSession` and the app
frame (sidebar, top bar with breadcrumb and account menu, the medical disclaimer at the bottom of
every page). Sign-in and the email-link pages (commit 4) stay outside it. Pages: `/` (dashboard),
`/analyses/new`, `/history`, `/benchmarks`, `/settings`, `/admin`; the sidebar and the breadcrumb
come from one list (`lib/navigation/nav.ts`). Like the backend's permission module (D49), the only
frontend file that looks at a role is `lib/session/access.ts`; today it only decides whether Admin is
shown. Someone who types `/admin` without being an admin sees "This page is for administrators.";
the admin API (M7) refuses them on the server either way. The breadcrumb starts at Dashboard
("Dashboard / History"). Signing out of all devices asks first, since it also ends sessions on other
computers. The dashboard shows only facts the app has: the account (email, role, whether a password
is set, two-factor on or off) and "Recent analyses", which stays empty until the list endpoint (M7).
A line says the analyses use a mock model, so nobody reads meaning into its results.

**D83. Menus and dialogs get the page's nonce for their scroll-lock style.**
Found by the screenshot run's console check: opening a Radix menu or dialog adds a `<style>` tag
(react-remove-scroll) without a nonce, which the CSP (D76) refused, so the page behind did not stop
scrolling. That library asks the small `get-nonce` package for a nonce; `StyleNonce` in the root
layout reads the nonce from one of Next.js's own scripts (browsers keep the `nonce` property readable
while hiding the attribute) and passes it on. The nonce is not added to the page data, and the CSP is
unchanged. `get-nonce` 1.0.1 is now a direct dependency at the version Radix already used, so there is
one copy. The browser check opens the menu and the dialog and fails on any console error.

**D84. Playwright arrives now, for the design-review screenshots.**
`@playwright/test` 1.65.2 (7-day cooldown, D10) and its Chromium, downloaded to the user's
Playwright cache (`%LOCALAPPDATA%\ms-playwright`), not the repository. `npm run screenshots` runs
`e2e/screenshots.spec.ts` against the app through Caddy at 1440 x 900 and writes `docs/screenshots/`.
Only `GET /auth/me` is answered by the test, with a synthetic clinician, so no account in the
development database is needed; pages, headers and the CSP are the real ones. Not in CI yet: the
Playwright suite against a fake API is commit 5.

## M4 design review of commit 3 — owner's changes (2026-12-15)

**D85. The test-model notice follows the API, not the build.**
Every analyzer class says whether it is a mock (`is_mock`, true for `mock-1`), and the signed-in
endpoint `GET /scans/analyzer` reports the analyzer new uploads go to (the worker's default) as
`{"name", "mock"}`. The dashboard shows "Analyses currently use a test model (mock-1). Its results
have no medical meaning." only while `mock` is true, so the notice disappears by itself when Phase 3
makes a real model the default. If the API cannot be asked, no notice is shown rather than a guess;
the results pages (M5) carry the disclaimer either way. It is under `/scans` because Caddy already
sends that prefix to the API (D75), and it is declared before `/scans/{id}`.

**D86. Breadcrumb and placeholder wording.**
Changes D82: a sidebar page shows only its own name in the breadcrumb ("History"); a page below one
shows the trail with the parent as a link ("Settings / Security"), from a list of nested page names
in `lib/navigation/nav.ts` that later milestones fill. Placeholder pages say what will be there in
user words ("Your past analyses will appear here."), without milestone names.

## M4 commit 4 — sign-in pages (2026-12-15)

**D87. The sign-in pages and how they behave.**
They live in `app/(auth)/`: a centred column on the plain page background with the product name as
a text logo (DESIGN.md), and a link to the privacy notice under every page. Sign-in, sign-up and
the code step send someone already signed in on to their `next` page; forgot password, reset,
verify email, check email and privacy are open to everyone (a signed-in user may still reset).
- Email links (D23): the page takes the token from after `#`, removes it from the address bar at
  once (so it is not left in the history or copied with the address), accepts only the token's
  shape (URL-safe, 20 to 200 characters), and sends it once; React's double effect in development
  cannot send a single-use link twice.
- Password fields have a show/hide button instead of a second "repeat password" field.
- After several failed sign-ins the API answers slowly on purpose (D21); after 3 seconds the page
  says so. A lock shows the API's text plus how long to wait, from `Retry-After`.
- "Confirm your email first" at sign-in offers a new link. The check-email page shows the address
  just used at sign-up; it is kept in memory only, never in storage, so after a reload the resend
  form is simply empty. None of these pages says whether an account exists, like the API.
- The code step accepts the 6-digit code or a recovery code; when the API says the sign-in has
  expired, the form is closed and points back to the password step.
- Sign in with Google is a plain link to `/auth/google/start`, styled to Google's guidelines for
  the standard button (their colours for light and dark, the four-colour G, Roboto Medium 14px,
  served from our own address by `@fontsource/roboto`, Latin, weight 500 only). The pages Google
  can return to for linking an account or finishing sign-up (`/sign-in/google/link`,
  `/sign-up/google`) come with commit 5; until then those two cases end on a "not found" page.
  The button is always shown; the frontend cannot tell whether Google is configured without
  starting a sign-in.
- The privacy notice (SECURITY.md section 11) says only what the system does: the account data,
  de-identification and encryption of scans, the security log (with the IP address of sign-in
  events, kept after an account is deleted), sessions with the browser name, no outside AI
  service, no trackers, only necessary cookies. Export and deletion are described as coming to
  Settings (M7). Sign-up links to it and needs the consent box ticked.

**D88. Password strength meter: zxcvbn 4.4.2, loaded on demand, checked against the server.**
The original `zxcvbn` package, which the backend's Python check is a port of, with the same rule
(12 to 128 characters, score 3 or more on the first 72 characters) and the same context words
(product name, the email, its local part and the parts of that). 822 KB unminified (about 400 KB
compressed, as agreed), loaded with `import()` only when a password page opens, so the rest of the
app does not carry it. A test runs 12 passwords through the meter and compares with the backend's
own verdicts (taken from `password_problems` on 2026-12-15): all 12 agree. The meter only advises;
the server's 422 message is shown under the field. On the reset page the meter does not know the
account's email, so it can accept a password the server then refuses for containing it.

**D89. Shared test setup and a live browser check.**
`vitest.setup.ts` supplies the browser parts jsdom lacks and Radix needs (ResizeObserver and three
element methods), once for every test file. `e2e/live-auth.spec.ts` runs the whole account flow in
Chromium against the real API and Mailpit (sign up, confirm from the email, sign in, sign out,
forgot password, reset from the email, sign in with the new password). It creates a synthetic
account (`e2e-<time>@example.com`) in the development database, so it runs only with `E2E_LIVE=1`.

## M4 commit 4 fix — Semgrep (2026-12-15)

The live check built its email-link pattern with `new RegExp` from the path, which Semgrep's
`detect-non-literal-regexp` refuses (CI failed on `d732c63`). It now picks one fixed regex literal per
link type; no `nosemgrep`. Checked with Semgrep 1.189.0 in Docker and the CI rule sets before the push.

## M4 commit 5 — security settings, Google pages, browser suite (2026-12-15)

**D90. A 401 from the two-factor settings is not always an expired session.**
Found while building the security page: `/auth/2fa/setup`, `/disable` and `/recovery-codes` answer a
wrong password (and a wrong code) with 401, the same status as an expired access token. The client
(D79) treated every 401 on a signed-in call as "refresh, send again, and if 401 again the session
has ended". For a wrong password that meant: one refresh, the password sent a second time (counted
twice toward the lockout, D42), and then the user signed out. These calls now use the client's
`refresh: "session"` mode: they refresh only when the 401 says `Sign in to continue.` (the API's
answer for a missing or expired session), and any other 401 is shown as the call's answer. A second
401 after a refresh counts as "session ended" only if it is that same text. Tested in Vitest
(counted once, no refresh, not signed out; expired token still refreshed once) and in the browser.
The backend is unchanged; `docs/api.md` notes the two meanings.

**D91. Playwright in CI: the production server and a fake API inside the tests (owner's answer 3).**
`playwright.ci.config.ts` starts `next start` on `127.0.0.1:3100` and runs `e2e/app/`. The fake API
(`e2e/support/fake-api.ts`) is installed with `context.route` on the API paths of the page's own
address (D75), so every tab of a test shares one server state, which the two-tab refresh check
needs. It follows `docs/api.md` where the pages depend on it: CSRF header required on every POST,
401 `Sign in to continue.` until one refresh, a second refresh ends the session (reuse), unknown
body fields refused, the two-factor and Google answers. Plain HTTP on loopback works with the real
CSP (browsers count 127.0.0.1 as secure: `__Host-` cookies, the clipboard and
`upgrade-insecure-requests` behave as on HTTPS; checked before choosing it), so CI needs no
certificate, Caddy, database or Redis. Every test fails on a console error (CSP refusals show up
there), with the expected 401s allowed only where a test says so. 13 tests: two-factor on, off and
new codes; a wrong password not resent; an expired token refreshed once; sign out of all devices;
Google link (with and without two-factor), finish sign-up, expired step, wrong page; sign-in with the
code step; and the M4 requirement in a real browser: two tabs with an expired access token send
exactly one refresh, with a control test that hides the shared lock and shows the fake does catch
two refreshes. New CI job "Browser tests" (Chromium installed by the pinned Playwright). The live
check (D89) also turns two-factor on with a real code computed from the shown key, signs in through
the code step with a recovery code and turns it off again, against the real API.

**D92. Security settings page; the QR code drawn in the page.**
`/settings` lists the settings pages; `/settings/security` ("Settings / Security" in the breadcrumb,
D86) has two panels. Two-factor authentication: Turn on asks for the password again (accounts
without one skip it and, if their sign-in is older than 10 minutes, are offered "Sign in again"),
then shows the QR code with the key in groups of four (copy button) and a 6-digit code field; the
recovery codes then appear once, with "Copy codes" and "Download as text file", and can only be
closed after ticking "I have saved these codes somewhere safe" (until then, leaving the page asks
first). When it is on: New recovery codes and Turn off, each in a dialog asking for the password
and a code from the app or a recovery code (D42; the dialog says wrong answers count toward the
lockout). Admins see that they must keep it on instead of Turn off (`lib/session/access.ts`).
Sessions: Sign out of all devices, with the same confirmation as the account menu (one shared dialog).
The QR code: the `otpauth://` link holds the secret, so it is drawn in the page and never sent
anywhere. `qrcode-generator` 2.0.4 (MIT, no dependencies, 7-day cooldown met) computes the modules;
`components/security/qr-code.tsx` draws them as one SVG path in React (no SVG string, no
`dangerouslySetInnerHTML`), error correction M, 4-module quiet zone, always black on white (scanners
read inverted codes poorly), so in dark mode it sits in a white square. A Vitest test draws the
modules to pixels and decodes them with `jsqr` 1.4.0 (dev only, Apache-2.0, no dependencies): the
scanner reads back exactly the link. The encoder keeps 8 bits per character, so non-ASCII text is
refused (otpauth links are percent-encoded ASCII). The dashboard's "Turn on" link goes to this page.

**D93. The pages after Google.**
`/sign-in/google/link` and `/sign-up/google` ask `GET /auth/google/pending` which step this browser
is in and show its email; the wrong page for the step forwards to the right one. Link: the email
read-only (so password managers fill the right password), the account's password, "Link and sign in";
a wrong password stays on the page (it counts toward the lockout); with two-factor on, the code step
follows; "Forgot the password? Reset it, then sign in with Google again." Finish sign-up: the same
role choice and privacy consent as sign-up (now one shared component); 409 (the address was
registered meanwhile) says so and points to sign-in. An expired step, on load or on submit, shows the
API's "start again" text with the Google button. Both are open only to signed-out visitors, like
sign-in.

## M5 commit 1 — scan files and MRI sequences (2026-12-15)

**D94. A scan can hold several labelled MRI sequences (owner's request).**
The real 3D model (Phase 3) is trained on BraTS and needs several sequences per scan (T1c, T2, FLAIR),
not one volume. Uploading them is not built now, but the tables allow it: `stored_files.sequence` is
`t1`, `t1c`, `t2` or `flair` (migration 0004). The database requires a label on every image, refuses
one on a mask (one mask covers all sequences of a scan) and allows one image per sequence per scan.
A quarantine file may carry a label, for uploads that name their sequence. A scan is thus "one
examination", and an analysis belongs to the scan, so neither table changes.
The default is `t1c`. It is an assumption, not something read from the scan: today nobody says which
sequence an upload is, and it may be another one. The interface must not show it as a fact, and images
stored before Phase 3 must not be treated as known T1c.
Still to do in Phase 3: the upload itself; matching by patient and study inside the sandboxed child,
because those identifiers are removed before anything is stored (D51); putting all sequences on one
grid, which one shared mask needs; `scans.upload_format`, which describes a single uploaded file; and
a way to ask `/scans/{id}/image` for a sequence.

**D95. Serving the cleaned image and the mask.**
`GET /scans/{id}/image` and `/mask`: own scans only, through the permission module
(`download_scan_file`), finished scans only, 300 files an hour per account, each one in the audit log
(`scan.file_viewed`, SECURITY.md section 12). The service refuses to open any other kind of file, so
the raw upload cannot be served. Files are decrypted 1 MiB at a time while they are sent, never held
whole. The first chunk is checked before the reply starts, so a damaged file is a clear error; damage
further on breaks the reply off short of its `Content-Length`, which the browser reports as a failed
download. The audit entry is committed before sending, so a long download holds no database lock.
The mask served is the one the newest facts card names, so a scan analysed again never shows an old mask.
`GET /scans/{id}` now also says which analyzer made the result and whether it is a mock. D85's
`/scans/analyzer` describes the current model only: once a real model is the default, old mock results
would otherwise lose their notice. A model name the code no longer knows counts as a mock.

## M5 commit 2 — upload page (2026-12-15)

**D96. A series is zipped in the browser, in a background thread, stored and renamed.**
`POST /scans` takes one file (D58), so several DICOM files or a folder become one zip. fflate 0.8.4 (MIT, no
dependencies, past the 7-day wait) writes it with compression off: quick, and the size is known before
starting, so the 500 MB limit is checked first. Files are renamed `000001.dcm`, `000002.dcm`, ... with one fixed
date, because names and folders often hold the patient's name; a `DICOMDIR` (a disc's index, which
lists patients) and files that are not DICOM are left out, and the page says how many. A zip the user made
themselves is sent as it is, names inside included; the worker never stores them (D51).
Files are read one at a time and finished pieces are handed to a Blob, so a series is not held twice.
The thread works under the CSP of D76 as it was: its script comes from our own address
(`worker-src 'self'`). Checked before building on it, in the production build and the development server.
The type and size checks repeat the backend's (`lib/upload/formats.ts`); the backend still has the last word.
Several series in one folder cannot be seen without reading the files properly, so the worker refuses them.

**D97. Sending, cancelling and leaving.**
The file goes out with XMLHttpRequest, because `fetch` cannot report upload progress. Before sending, the
session is refreshed unless any tab did so in the last 5 minutes, through the same cross-tab lock as
every refresh (D79): the API checks the session when an upload starts, and a 401 would mean sending
everything again. Cancel stops the thread or the connection and keeps the choice; the API deletes the partial
file. It is not offered once every byte is sent, when the scan may already be accepted. The API used to log
a cancel as a server error with a traceback; it now treats it as an ordinary event. An upload that
was started counts toward the 20 an hour (D59), also when cancelled.
Leaving during an upload asks first: closing or reloading (the browser's own question), links in the
app, and Back and Forward. The last needs the browser's Navigation API; a browser without it leaves
without asking, and the upload stops. Signing out does not ask.

## M5 commit 2 fix: timing in the Google link test (2026-12-15)

CI failed on `f5dd5ff` in "link to an existing account with its password": one refresh more than counted before
the wrong password. The app was right and the test was not: a page opened while signed out asks `/auth/me` and, on
its 401, tries one refresh in the background (D79). The test could count before that refresh was sent. A call
log shows it leaving before "Link and sign in" is clicked, and only the link call after it. The test had this race since
M4 (the request code did not change in commit 2); under load it failed here 1 time in 25.
Now the test waits for each page's own check and then demands more: after a wrong password the link call is
the only API call. A Vitest test checks the same on the client. Both fail when `googleLink` is
changed on purpose to allow a refresh.

## M5 commit 3: results page and 2D viewer (2026-12-15)

**D98. One page per scan, from upload to result.**
`/analyses/<id>` asks `GET /scans/{id}` every 1.5 seconds (every 4 after half a minute) until the scan is
finished. The elapsed time counts from the server's `created_at`, so a reload does not restart it. If a check
fails, the page says so and keeps checking. After an upload the browser goes straight there. The id from the address is
checked to be a UUID before it becomes part of an API path, so `/analyses/..%2Fauth%2Fme` reaches nothing.
The disclaimer is inside the result panel, between the confidence and the location. Confidence is rounded down: 69.9 %
must not read as 70 % beside "Uncertain". An outline that cannot be loaded is reported; an image
without it would look like "no tumor". 3D scans show their result and "The viewer for 3D scans is not
available yet." until commit 4.

**D99. The 2D viewer draws in the page, without a viewer library.**
Two canvases: the image through window and level, and the mask over it. Our own small reader takes only the NIfTI files
our worker writes and refuses anything else; the browser unpacks the gzip and decodes the PNG. No new package.
Single slices follow the agreed convention (patient's left on the right of the screen), which shows a
DICOM slice as its own viewer does; no side is marked (D74). The first window is the full range for PNG and JPEG
and the 1st to 99th percentile for DICOM and NIfTI, so a few bright pixels do not darken the rest. The
tumor is cyan, which no status uses. Dragging changes window and level, or moves the image; the wheel zooms.
Every control also works from the keyboard. On a touch screen a drag over the image does not scroll the page.

**D100. A DICOM slice without position data is stored as a plain axial slice.**
It used to get an identity orientation, which the viewer would show turned by 180 degrees. Found before the
viewer was built on it. Such slices analysed before this change (development data only) are still shown turned.

## M5 commit 4: 3D slice viewer (2026-12-15)

**D101. The slice viewer is the 2D viewer plus a stack of slices.**
Window and level, zoom, move and the outline are the same code for both. A 3D scan adds three planes (axial,
coronal, sagittal), a slice slider, the tumor's slices marked under it, and "Jump to tumor", which goes to the slice
where the tumor is largest. The viewer opens there; without a tumor it opens in the middle. Each plane keeps
its slice. Window and level are set for the whole volume, so slices can be compared, and stay when the plane changes;
zoom and position do not. Pixels are drawn with their real size in mm, so thick slices are not squashed.
The wheel goes through the slices (up: towards the head, the front or the patient's right), and Ctrl with the wheel zooms.
Arrow keys change the slice, Page Up and Page Down go ten, Home and End go to the ends, Shift with the arrows
moves the image. On a 2D image the wheel still zooms.

**D102. The edges are marked in 3D, with the patient's left on the right of the screen.**
R, L, A, P, S and I stay at the edges of the viewer whatever the zoom, with a line explaining them. They rely on stored
volumes being in the closest RAS+ orientation (D51). An outline that is empty or of another size than the image
is reported as missing, never shown as "no tumor".
Known gap: a NIfTI file may not say how it is oriented (sform and qform codes 0). It is accepted, and its sides are
then assumed, in the letters and in the hemisphere fact (since M3). DICOM series always carry their orientation.
Closed by D104.

**D103. A volume is unpacked into one buffer of the announced size.**
Up to 640 MB, so it is never held twice, and a damaged file cannot unpack to more than its header says. If the browser
has no room, the page says so; the result itself stays visible.

## M5, before commit 5: files without a recorded orientation (2026-12-15)

**D104. No location claims for a file that does not record its orientation** (owner's decision).
A NIfTI file with qform and sform codes both 0 does not say which way round it is; the reading library then assumes one.
Left/right, front/back and up/down are all a guess, so with a tumor `hemisphere` is `cannot_verify` and
`regions` is `[]`. `volume_ml` stays: the size does not depend on the direction. `build_facts_card` drops whatever
the model reported, and the card refuses regions beside `cannot_verify`. One code that is not 0 is enough.
The worker stores the fact on the scan (`scans.orientation_missing`, migration 0005), because the facts card alone
does not show it when there is no tumor. `GET /scans/{id}` returns the reason as `orientation_warning`. The viewer
then marks no edge, and says that the plane names are assumed too. A DICOM series always records its orientation.
Limits: scans analysed before this change keep their side, because the upload is deleted and cannot be checked again.
The stored clean file always states an orientation in its own header, also here; the export (M7) must not pass it on
as known.

## M5 commit 5: last checks (2026-12-15)

**D105. Sample files are made by a script, not stored.**
`backend/tests/make_samples.py` draws a head and writes a PNG, a DICOM series, a NIfTI file without an orientation and
a blank picture, to a folder outside the repository. Nobody needs a real scan to try or show the app. A test checks
that the mock model finds a tumor in them, with a side in the series.

**Live checks share one account.** Each test used to sign up its own, and the limit of 10 sign-ups an hour per address
(D20) stopped the last of them. The limit was right; the tests now use two accounts in all.

**The wait is said once.** "Too many requests" carried the seconds in its text, and the page added the wait from
`Retry-After`: "Try again in 1566 seconds. Try again in 27 minutes." The API's text is now "Too many requests."; the page
adds the wait for a 429 only, because the 503 text says it itself.

## M6 commit 1: report backend (2026-12-15)

**D106. The report format is the one of the RAG work package** (owner's decision).
`{"findings": [sentences], "impression": [sentences], "sources": [chunk ids], "model": "<name>"}`, one sentence per item, so
the real report writer plugs in without a change. The rules are in `docs/api.md`, the code in
`app/reports/contract.py`. Two sentences in one item are refused: one status would cover both, and a wrong half
could hide behind a right one. Statuses are kept beside the report (`checks`), never inside it. Clinical
information, the notices and the disclaimer are added by the app, so they do not depend on a writer.

**D107. The checker gets the mask file as well as the facts card** (owner's decision).
The real check (CGVM) compares sentences with the mask itself; the mock uses only the card. The checker gets a
`MaskFile` with the `path` and a `read()`. The file at that path is encrypted (D52), so a path alone would be of no use, and a
decrypted copy on disk would break D62. `read()` gives the decrypted mask in memory. A result that names a mask which is
not stored gets no report.
(The next paragraph was replaced by D115.)
"Verified" means that everything comparable in the sentence matches the outline. The outline does not show the tumor
type, so "a glioma in the left frontal lobe" is "cannot verify" even when the place is right; otherwise the label would
seem to confirm the type.

**D108. One list of regions.**
`Region` in `app/inference/contract.py` has been the list since M3 (D69). The writer takes its names from it, and the words the
checker looks for (`REGION_WORDS`, "cerebellar" for cerebellum) stand next to it. A test checks that every region has them and
that writer and checker agree on each. It has 12 regions: the 10 of the owner's example, plus basal ganglia and thalamus.

**D109. Deliberate mistakes of the mock are marked in the stored data** (owner's decision).
A mock that is always right would never show "Contradicted". In about 1 in 4 results with a left or right side the mock
writer names the wrong side in one sentence, always for the same results. Such a report has `test_fault` true in the `reports`
table, in the encrypted file and in the audit entry, and the API sends a text that says so. The checker is not
told; it finds the mistake itself. Only a mock may set the mark: from any other writer the report is refused, so a
real error can never be passed off as a test.

**D110. Reports are written by the worker and stored as one encrypted file.**
The real writer will be slow, so a report is a job with its own queue; waiting scans go first. One row per analysis in `reports`
(migration 0006), and the text with its checks in a stored file of the new kind `report`, with its own key. No database
transaction is open while the writer runs. A failed report keeps nothing and can be asked for again. The worker does one
job at a time, so in Phase 3 a slow report will hold up new scans unless a second worker runs.
The API says why a report names no location; the writer sees only the facts card, which does not hold the reason.

**D111. "We could not confirm this is a brain MRI"** (owner's decision).
The real gatekeeper refuses about 0.8% of real brain scans, so the message does not claim that the scan is something else, and
says what to try: "Check the file, or try another series from the same examination." Changed now, for the mock too.

## M6 commit 2: PDF export and the report schema (2026-12-15)

**D112. The PDF says everything itself.**
It leaves the app, so the disclaimer and the test-model notice are on every page, with "Page 1 of 3" so that a lost page is
noticed. At the top: "uncertain", a warning with the number of contradicted sentences, the notice about a deliberate test
mistake, and why no location is named. Contradicted sentences stay, marked by a word and a background, with the evidence.
It holds no patient name, account or scan image. The only link to the scan is its random id ("Scan reference"), so whoever
files the PDF has to note the patient themselves. It is made in memory for each request and never stored, so there is no second
copy to encrypt or delete. Permission `download_report`, 60 an hour per account, audited as `report.downloaded`.
The texts come from `GET /scans/{id}/report`, so page and PDF cannot differ; `test_model` was added there.

**D113. All text in the PDF is escaped in one place.**
ReportLab reads paragraphs as markup, in which an `<img>` tag opens a file or an address. Text gets into a paragraph
only through one function that escapes it. Tested with tags that name a file and an address: they are printed as text.
IBM Plex Sans is embedded (DESIGN.md allows it; SIL Open Font License, files from IBM/plex commit `ba3013d`), because the
standard PDF fonts lack characters such as "≥". A character the font lacks is printed as its code, `[U+8166]`, never as an
empty box that could hide part of a sentence.
New packages: reportlab; for development only jsonschema, pypdf and two type packages.

**D114. The report format as a JSON Schema, with a script that works alone** (owner's request).
`report.schema.json` and `check_report.py` in `backend/app/reports/` need only Python and `jsonschema`, so a writer can be
checked without the app. The contract in code stays the one that decides; a test runs the same valid and broken reports
through both, and compares them on every assigned Unicode character. Only the app refuses characters that Unicode has not assigned.

## After M6 commit 2: four sentence statuses (2026-12-15)

**D115. A status is about the location claim only** (owner's decision; replaces the meaning of "verified" in D107).
"Verified" read like a judgement on the whole sentence, and "Cannot verify" stood beside sentences with nothing to verify.
Now: "Location verified" (green), "Location contradicted" (red), "Cannot verify" (grey: a location claim exists, but there is
nothing to compare it with) and "No location claim" (a plain dash, no colour: tumor type, "the result is uncertain", "review is
required"). Side, region and volume count as location claims. With several claims the worst status wins: contradicted, cannot
verify, verified. So "a glioma in the left frontal lobe" is now "Location verified", and its evidence adds that the outline does not show
the type. "There is no extension into the right hemisphere" names a side the outline cannot rule out: "Cannot verify".
In the API the new value is `no_location_claim`; the other three keep their names, so stored reports still open. Reports written before this
change (development data only) keep their old statuses. `report.schema.json` does not change: it describes what a writer returns,
and statuses are never part of that (D106).

## M6 commit 3: report page (2026-12-15)

**D116. The report page shows what the PDF shows.**
`/analyses/<id>/report`, opened with "Write report" or "Open report" on the result page. It waits for the report like the result page
waits for a scan (one shared polling hook), then shows it with the notices, statuses and evidence of the PDF. Both take their
notices from `GET /scans/{id}/report`; the warning about contradicted sentences moved there for that (`contradicted`).
The evidence stands under each sentence. DESIGN.md says "on hover", but a touch screen has no hover, a keyboard user would miss it, and
the PDF prints it too. The disclaimer is inside the report, after the impression, and in the footer of every page.
The dash has the text "No location claim" for screen readers. A sentence that arrives without a check is shown as "Cannot verify", never
as verified. The PDF is fetched through the API client, so an expired session is refreshed first and a refusal is
shown on the page instead of being saved as a file.

## M6 commit 4: design review and browser tests (2026-12-16)

**D117. The evidence is always shown under its sentence** (owner's decision).
Settles the difference between D116 and DESIGN.md, which said "on hover"; DESIGN.md is changed. Two more points of the review:
the sidebar is as tall as the page (its links still stay in view while scrolling), and on phone width the breadcrumb shows only the
current page name. The way back from the report is then its "Back to the result" button. A long email address in the top bar is shortened
before the page name is.

**D118. The report page is tested in Chromium, in Firefox and with a touch screen.**
`e2e/app/report.spec.ts` runs three times; the touch run imitates a phone and taps instead of clicking. `frame.spec.ts` (sidebar and
breadcrumb) runs in Chromium and Firefox. The other browser tests stay Chromium only. Not tested: Safari, and real phones.
The live check `e2e/live-report.spec.ts` goes from an upload to the downloaded PDF, reads the PDF's text back with pypdf and compares it
with the page. It uses a series for which the mock is uncertain and names the wrong side on purpose, so every warning is covered.

## M7 plan review and commit 1: history (2026-12-16)

**D119. Answers to the M7 plan** (owner's decisions).
Admins are made and removed on the command line only, as in D44: a stolen admin session must not be able to make more
admins. An admin gives up that role before deleting their account. The file with the latest audit hash outside the database,
planned in D13 for M7, is not built: security is frozen to what the milestones need. It is under "Later improvements". The
known limit of D13 therefore stays: deleting the newest entries of the log is not noticed by "Verify chain".
Benchmark figures come from a checked file with results measured on Kaggle, labelled as not being the model in this app.

**D120. The history list.**
`GET /scans` gives one's own scans in pages. A page starts after a time and an id, not at a number, so a scan that is added or
deleted meanwhile does not make another one appear twice or go missing. The filters are in the page's address, so the
dashboard links to a filtered list and Back returns to it. Migration 0007 replaces the index on the owner by one on owner and time.
File names are never stored (D51), so a row shows time, result, type and the first 8 characters of the scan reference that the
PDF prints. No free-text label is offered: people would type patient names into it.
The list says when a test model made its results, like the other pages (D85). "Analyses this month" counts finished
analyses from the first of the month where the user is.

**D121. Deleting one scan.**
In any state, after one question, without undo. The rows and with them the keys go in one transaction; the files are removed
after it. A file that is in use stays behind unreadable until the worker's cleanup. A worker busy with the scan finds it gone and
drops its result. Rows are locked in the same order as by the report code (result, report, scan, audit log). A test runs
deletions against report requests and report writing on real parallel connections.
The audit log keeps `scan.deleted` with the scan's random id and the number of files.

## M7 commit 2: export my data (2026-12-16)

**D122. The export, and files that do not claim what is not known.**
`GET /auth/me/export` sends one zip: account, scans, results, reports, and a README. It is made while it is sent and never
stored, like the PDF (D112). Files are decrypted piece by piece, so a large account needs no memory, and no database connection is
held meanwhile. Each file is checked to its end before it goes in; a damaged one is left out and named in `result.json`, so it does
not cost the user the rest. The address is under `/auth`, which Caddy already sends to the API (D75).
(Replaced by D123: the next three sentences.)
Not inside: the raw upload, secrets and hashes, and the security log (SECURITY.md section 11 lists scans, results, reports and
account info). The page and the README say so. The password is not asked for again; the export is limited to 5 an hour and audited.
Orientation: a single DICOM slice without position data now counts as `orientation_missing`, so its result shows the notice of
D104. The stored files themselves say "not known" (qform and sform codes 0) for such scans, and for every outline of a PNG or JPEG,
so any program that opens them is told, not only readers of the notes. Files stored before this change keep their old codes; the note in
`result.json` covers them, except single DICOM slices without position data that were analysed before (development data only).
Sequence: `t1c` is given with `"known": false` and a note that it is only a default (D94).
Found on the way: FastAPI's `@app.middleware("http")` ends a reply normally when its body fails halfway, so a broken-off zip looked
complete. The CSRF check and the security headers are now plain ASGI middleware with the same rules; a test runs a real server.
In the tables, a finished scan without a report shows "Write report", which opens the report page with its button.

## M7 commit 3: delete my account (2026-12-16)

**D123. The export asks who is there, and holds one's own security log** (owner's decision; replaces part of D122).
Export and deletion need the password again and, with 2FA on, a code, as the two-factor settings do (D42): a stolen session alone
can neither take everything nor destroy it. The check is in one place (`app/api/owner_check.py`), and wrong answers count toward the
sign-in lockout. The export is therefore a `POST`: a password does not belong in an address, and no link can start it.
`security-log.json` has the user's sign-ins, failed sign-ins, password and 2FA changes and earlier exports, with the IP address.
Entries about scans and reports are left out. A change an administrator made to the account is inside without saying who it was.
A failed sign-in can carry the address of somebody who tried to get in; that is what the owner of an account wants to see.
Found on the way: the user row was locked but not read again, so two requests at the same moment could have used one code
twice. It is read again now.

**D124. Deleting an account.**
One transaction deletes the user row, and the database deletes everything that points to it, keys included (SECURITY.md section 9). A
test fills every table and checks that nothing is left, so a table added later cannot be forgotten. The files go after that, as in D121.
Uploads wait for the same lock on the user row: one that is still arriving is refused and leaves nothing behind. Rows are
locked in the usual order; a test runs deletions against reports and renewed sessions on real parallel connections.
The audit log keeps its entries, as the privacy notice says: without the account, the random id in them leads to nothing. They still
hold the IP addresses of sign-ins. No waiting period and no undo: SECURITY.md asks for a permanent deletion, and "Download my
data" is on the same page. Admins are refused (D119).

## M7 commit 4: admin page and audit log (2026-12-16)

**D125. What an admin can do in the browser.**
See the accounts, switch one between clinician and researcher, reset two-factor for someone who lost the phone, read the audit log and
verify it. Not: make or change admins (D119), delete accounts, or open anyone's scans, results or reports; the list does not even
count them. Changes ask for the admin's own password and code (D123), and the user gets an email. The role check is in
`app/core/permissions.py` like all others. The endpoints are under `/auth/admin`, because Caddy sends `/auth` to the API and `/admin` is
the page. Looking at the accounts or the log is recorded too, but at most once in 10 minutes per admin and list, or the
log would mostly show itself. A two-factor reset leaves only the password, so the dialog tells the admin to check who is asking.

**D126. What "Verify log" proves.**
It finds an entry that was changed, inserted or removed. Two things it cannot find: that the newest entries were deleted (D13), and that
someone with full rights on the database changed an entry and then wrote all later ones anew, because the hashes have no
key. The second was not written down before. The outside record of the newest hash (Later improvements) finds both.
The page says so next to the button.

## After M7 commit 4: owner's review (2026-12-18)

**D127. Failed attempts are exported without their IP address** (owner's decision; replaces the last sentence of D123 on this point).
The address of a failed attempt may belong to someone else, and the export holds nothing about other people (SECURITY.md section 11).
`security-log.json` keeps the entries `auth.login_failed`, `auth.account_locked` and `auth.refresh_token_reused` (the sign of a
stolen session), each with its reason and time, but without `ip`. Successful sign-ins and the user's own changes keep it. Only the
export changes: the audit log itself still holds every address, and admins see them on the audit page, as the privacy notice says.
The README in the zip, the Your data page, `docs/api.md` and SECURITY.md section 11 say so. Checked by a test and in the live check.

M8 moves after Phase 3 in CLAUDE.md's build order too (progress.md had it since 2026-12-16). The owner's Phase 3 additions (Grad-CAM
overlay and shortcut test, sample scans, ground-truth compare, cine, model card) are in progress.md under Phase 3.

## M7 commit 5: benchmarks, live check (2026-12-18)

**D128. The Benchmarks page reads the checked results file through the API.**
`GET /evaluations` reads `docs/benchmarks/phase1_offline_results.json` (setting `BENCHMARKS_FILE`) on every request and checks it with
strict Pydantic models: no unknown fields, only the five known metrics and each 0 to 1, whole positive case counts that match the
per-class counts, a date not in the future, at least one limitation, and the label exactly "Offline evaluation on Kaggle, not the model
running in this app". Anything else refuses the whole file: the API answers 500 and logs why, so a broken file is seen, not shown as
"No benchmark results yet" (that is only for a missing file). A test checks the committed file, so a bad edit fails CI.
The API, not the frontend, reads the file: one strict check in the language of every other input check, and the page needs no new
build when the file is corrected. The path is `/evaluations` because `/benchmarks` is the page; Caddy and the sign-in redirect
guard (`safe-next.ts`) list it with the other API paths. Caddy must be restarted once to read the new path.
On the page every row shows its model, dataset, number of cases (and per class), the date, the label and the Kaggle notebook. Rows are
split into "Models chosen for the app" and "Compared, not chosen", with the limitations and the meaning of each metric below. The
label is also on top, in the neutral info colour: amber is kept for uncertain results (DESIGN.md). The file's `source` line is not
sent, because it names the Kaggle account. No model card yet: that is Phase 3.

**D129. The Firefox report test that failed 1 in 10: what happened.**
Reproduced with traces under load: the full browser suite 6 times with 8 workers on this 4-core laptop. 11 of 384 runs failed, all
but one in Firefox. One failed exactly like the original: after "Write report" the address did not change within 5 seconds. The trace
shows that the click was handled and the POST was sent once; nothing was lost. The time went into Firefox itself: Playwright's click
took 6.3 seconds to be delivered while every core was busy, and the CSRF token, the POST and the new page came after it (about 8.7
seconds in all). The other Firefox failures were 30-second test timeouts in the same overloaded browser; the one in Chromium
was the session test's control, which needs two refreshes to overlap and timed them badly under load. At 4 workers (the local default,
half of the 8 logical cores) the same test passed 30 of 30 alone and 256 of 256 in the full suite, but its step "click to new address"
reached 2.7 of its 5 seconds. CI runs 2 workers, and the failure had been seen locally, not in CI.
So the cause is a busy machine, not the app and not a race in the page: the report page and its polling were checked too (the client
object never changes, so polling never restarts and never skips "Report in progress"). The fix is to run the suite locally as in CI,
with 2 workers; no timeout was raised. With 2 workers: 201 of 201 runs (the suite 3 times).
Found on the way: a comment containing "@api" near the top of `safe-next.ts` made Vitest 5.1.2 fail to load every test file that
imports it ("Cannot read properties of undefined (reading 'config')"); a plain trivial test still passed. The comment is reworded.

## After M7 commit 5: owner's decision (2026-12-19)

**D130. No benchmark results in the app until the real models are integrated (Phase 3).**
Owner's decision. `docs/benchmarks/phase1_offline_results.json` is deleted from the repo. The Phase 1 results are kept outside
the repo and come back in Phase 3 with the real models, so the figures on the page then belong to models the app actually runs.
Until then `GET /evaluations` finds no file and the page says "No benchmark results yet". Kept, unchanged: the page, the endpoint,
the strict file check (D128) and the setting `BENCHMARKS_FILE`, which still defaults to that path.
Tests: the backend test that checked the committed file now checks that no file is committed and that the API answers "none yet";
the file check keeps its own tests with a made-up file. The browser suite's fake API answers "none yet" by default; the layout tests
(label on every row, phone width) use made-up figures from `e2e/support/synthetic-evaluations.ts`, no longer the real file.
Screenshots `benchmarks-*.png` show the empty page. The deleted file is still in the git history of this branch (commit `af80624`,
including its `source` line naming the Kaggle account); removing it from history would mean rewriting a pushed branch, which needs the
owner's go.

## Phase 3 step 1: claim extractor (2026-12-19)

**D131. The claim extractor is rule-based and finds four kinds of claim** (owner's plan).
`backend/app/reports/claims.py` replaces the word finder. It is the checker, so it has no LLM and no randomness: the same
sentence always gives the same claims. Spec and labels: `ml/evaluation/claims/README.md` and `claims_dev.jsonl`. Per sentence
it returns location (side paired with a region), volume (mL, ml, cc, cm3, cm³), size (largest dimension in mm) and midline
crossing, each with polarity, certainty and the character span it was read from. Region words stay in the one list,
`REGION_WORDS` in `app/inference/contract.py`, now with the synonyms (putamen, pons, vermis, sella turcica, pituitary fossa and
more), the lobe prefixes for words like "frontoparietal" and the midline structures, which take "midline" but never left or right.
How it reads a sentence: it blanks out what is not about the tumor's place (midline shift with its amount and direction, the horns
of the ventricles, sinuses and skull bones); cuts the sentence into phrases at ";", "but", "whereas" and similar, and at ",", "and"
and "or" unless a list of regions goes on; pairs a side only with the region right after it ("right frontal lobe", "left-sided
caudate nucleus") or "on the left" right after the region; and lets negation and hedge words act on the claims after them in
their phrase. A region that is the subject of its phrase also takes them from its predicate ("the pons is not involved").
Where the README says nothing, these readings were chosen and are tested:
- A region the tumor only presses on is no claim, for every region, not only the ventricles: "mass effect on", "compression of",
  "abuts", "is effaced". A ventricle also counts only when its phrase says nothing of its size or hydrocephalus.
- After a region, "is normal", "is unremarkable", "is not seen" negate it. "Unlikely" is negated and hedged.
- Hedges besides the README's: might, could, suspicious, suggestive, presumed, perhaps, questionable, concerning for. "Appears"
  is not a hedge. "Approximately", "about" and "up to" are not either.
- "The thalami" alone means both sides. "Left and right frontal lobes" is bilateral.
- A side with a lesion word makes a side-only claim; tumor types count as lesion words ("a left convexity meningioma"). A side-only
  claim is dropped when a region claim in the sentence already names that side.
- "Pituitary gland" is not the sellar region: the README lists sella, sella turcica, sellar, suprasellar and pituitary fossa.
- A comparison with an earlier study, and a phrase saying something "cannot be determined", make no claim. For refusing a
  report that names a place when none can be verified (`build_report`), `names_location` still counts both, so a writer cannot
  slip a side in that way.
- The same claim twice in a sentence is one claim ("the genu and body of the corpus callosum").
A behaviour change that follows: "There is no midline shift, and the volume is 24.1 ml." was "Cannot verify" (the old finder
treated any "no" as negating the whole sentence); it is now "Location verified", because the shift is not a claim.

**D132. Claims are stored with each sentence check and shown on the page and in the PDF.**
`SentenceCheck.claims` holds every claim with its own status (`ClaimCheck` in `app/reports/contract.py`, strict like the rest).
A stored report is refused if a claim's span lies outside its sentence. Reports checked before this change have no claims and
still open (`claims` defaults to empty). Under each sentence the page and the PDF print one line per claim, in the same words
(`claim_line` in `pdf.py`, `claimLine` in `report-document.tsx`): `"insula": location insula, negated. Cannot verify.` The quoted
words are plain text (React escaping; the PDF's one escape function, D113). The dash note now says "without a side, region,
volume, size or midline crossing".

**D133. How the mock checker judges a claim** (owner's answers to the plan).
1. A negated claim is "Location contradicted" when the facts card shows exactly what it denies (same region, and the same side if
   one is named); otherwise "Cannot verify", because the outline cannot prove that something is absent (as in D115).
2. A hedged claim is checked like a definite one: a possibly wrong side is still wrong. Page and PDF say "hedged".
3. Size and midline crossing are "Cannot verify": the facts card holds neither. The real checker (CGVM) can measure both on the mask.
The sentence status is still the worst of its claims (D115); the four statuses do not change.

**D134. The evaluation script, and the freeze.**
`ml/evaluation/claims/eval_claims.py <file.jsonl>` pairs predicted and labelled claims within each sentence (same type; a location
needs the same region, or the same side when one has no region; numbers equal within 0.05) and prints precision, recall and F1 per
claim type (detected, and exact with every field right), per field (side, region, polarity, certainty), the sentences labelled with
no claims that got one anyway (false alarms), and every mismatch with the spans. Spans are not labelled, so they are printed, not
scored. It imports the extractor from `backend/`, so it runs with `uv run --project backend`.
Frozen on the dev set at 100.0% precision, recall and F1 for every type and field, 0 false alarms in 22 no-claim sentences
(178 sentences, 194 claims). The dev set was used while building, so this number says little on its own; the rules were written from
the README, and 78 tests with sentences not taken from the dev set cover them. A test keeps the dev score at 98% or more.
The held-out test set (464 sentences) is run once, after the tag `claims-extractor-frozen`, and its numbers are reported as they
come out. Changing the extractor after that would make them no longer a fair test.

## Phase 3 step 1: held-out test of the claim extractor (2026-12-19)

**D135. Held-out result of the frozen claim extractor: run once, reported as it came out.**
The owner's held-out set `ml/evaluation/claims/claims_test.jsonl` (464 sentences, 51 of them with no claim) was run once on the
frozen code: HEAD was the tag `claims-extractor-frozen` (commit `403ba9b`), with no difference in `claims.py`, `contract.py` or
`eval_claims.py` and no change before or after the run. The labels were not edited. Full output: `results_test_frozen.txt`.
- Detected: location 100.0% (407 of 407), volume 100.0% (33), midline crossing 100.0% (40); size P 93.8%, R 100.0%, F1 96.8%
  (48 found, 45 labelled).
- Exact, every field right: location P/R/F1 98.8% (402 of 407); volume, midline crossing 100.0%; size as detected.
  All types: P 98.5%, R 99.0%, F1 98.8%.
- Per field: side 98.8% (402 of 407), region 100.0%, polarity and certainty P 99.4%, R 100.0%, F1 99.7% (528 found, 525 labelled).
- False alarms: 3 of 51 no-claim sentences got a claim.
The 8 mismatches are two kinds:
1. Bilateral from "both" after a plural region (5): "The frontal lobes are both involved by tumor." gives the frontal lobe with no
   side instead of bilateral. Same for the occipital, temporal and parietal lobes and the cerebellar hemispheres. The rules read
   "bilateral" only from "left and right ... lobes" or "the thalami" (D131).
2. Midline shift read as a size (3, also the 3 false alarms): "Midline shift measures 10 mm toward the left." gives a 10 mm size
   claim. The shift is blanked out when written as "10 mm midline shift" or "midline shift of 10 mm", but not with "measures".
   In the app such a sentence would show "Cannot verify" (D133) instead of a dash.
These are not fixed here. A fix would change the frozen extractor, and its new score could not be judged on this set any more,
which is now seen; it would need new sentences. The dev score (100.0%) was on the set used while building; this is the number to quote.

## Phase 3 step 1: claim extractor v1.1 (2026-12-19)

**D136. v1.1 fixes the two kinds of held-out error; its scores are not a fair held-out score.**
Owner's decision. v1.0 (tag `claims-extractor-frozen`) keeps D135 as its reported held-out result. v1.1 (tag
`claims-extractor-v1.1`) changes `claims.py` in two places:
1. "Both" after a plural region means both sides: "the frontal lobes are both involved", "the parietal lobes both show",
   "the frontal lobes may both be involved" give a bilateral claim ("both frontal lobes" already did). Not after a list:
   "the frontal and parietal lobes are both involved" means the two lobes, so no side; a singular region takes no side from
   "both". The claim's span stays the region's words, so "spared", "not involved" and "may be involved" after "both" still
   negate or hedge it; the negated and hedged predicates now skip a "both".
2. A midline shift is never a size or volume, however it is written: "midline shift measures 10 mm", "the midline is shifted
   by 8 mm", "the midline is shifted to the left by 5 mm", "8 mm of midline shift", "a 6-mm leftward midline shift",
   "deviation of the midline by 4 mm", "shift of the midline structures amounts to 12 mm". When the shift follows "causing",
   "with", "produces" and similar, a following "measures" belongs to the mass: "the mass causing midline shift measures 3.5 cm"
   keeps its 35 mm size.
Unit tests: 22 new sentences, none copied from the dev or held-out set. No label was changed.
Results, v1.1, after seeing the held-out errors: not a fair held-out score.
- Dev set (178 sentences): 100.0% precision, recall and F1 for every type and field; 0 false alarms in 22.
- Held-out set (464 sentences): 100.0% for every type and field; 0 false alarms in 51; 0 mismatches.
  Files: `results_dev_v1.1.txt`, `results_test_v1.1.txt`.
The held-out set was used to find these errors, so it can no longer test the extractor fairly. The next fair test is real
report sentences written by the local LLM (from Ayesha), labelled before the extractor is run on them, run once.

## Phase 3 step 2: CGVM atlas region map and mask facts (2026-12-20)

**D137. Atlas: SRI24, one 12-region map on the BraTS grid** (owner's decision).
SRI24 (Rohlfing et al. 2010, CC BY-SA), because BraTS data are co-registered to SRI24 at 1 mm: its label maps are
240 x 240 x 155 voxels, the BraTS grid. One map with the app's 12 regions, each with a left and a right side:
label = region code x 10 + side (1 left, 2 right), region codes in the order of `Region`; 0 = no region. Stored in RAS+
order in `backend/app/cgvm/atlas/` with a flags volume (bit 0 filled by the nearest-region step, bit 1 midline
structure), the label table `regions12.json` and a README with the credit and the licence. The map is derived from
CC BY-SA work, so it is CC BY-SA too.
Source: the official release on NITRC sits behind a licence page and a bot check, so `ml/atlas/download_sri24.py`
fetches the copy in github.com/neuroconductor/sri24, pinned to commit `222b69c` with a SHA-256 for each of the
6 files, into `ml/atlas/raw/` (git-ignored). The owner downloads the official `sri24_labels_nifti.zip` once by hand;
it is then compared voxel by voxel. The orientation of the copy was checked from the anatomy, not only the header:
left-labelled structures, frontal lobe and top of the brain lie where the header (LAS) says.
`ml/atlas/build_regions.py` writes the same bytes from the same input (no time stamp in the gzip header).
The download opens a URL only after `check_url()` allows it: https on `raw.githubusercontent.com` only, no port or
user part; `file://` and every other host are refused before anything is opened (tests in `test_atlas_download.py`).
The `nosemgrep` on that one `urlopen` line names this check as its reason (Semgrep rule dynamic-urllib-use-detected).

**D138. How the 12 regions are built from SRI24's labels, and the gaps** (owner's plan; fixes proposed and accepted).
First rule that applies wins: ventricles; corpus callosum; basal ganglia (AAL caudate, putamen, pallidum; LPBA40
caudate, putamen); thalamus (AAL); brainstem (pons from tzo116plus, LPBA40 brainstem); sellar region; cerebellum
(AAL vermis and hemispheres, LPBA40); insula (AAL, then LPBA40); lobes (AAL, then LPBA40). Gaps and fixes:
- The lobe labels cover only 76% of the brain and 60% of the white matter: every other brain voxel takes the nearest
  region (about 15% of the brain), flagged, so each region's evidence can say how much of the tumor sits in such
  voxels. Ventricles, corpus callosum and the sellar box are not sources for this fill (periventricular white matter
  must not become "ventricles", and the callosum's width is a definition).
- Labels outside the 12: anterior cingulum, olfactory, gyrus rectus go to frontal; posterior cingulum to parietal;
  hippocampus, parahippocampal gyrus, amygdala, fusiform gyrus to temporal; lingual gyrus to occipital (as AAL).
  Two AAL labels straddle the frontal/parietal border (paracentral lobule, middle cingulum); putting them in frontal
  made frontal reach far back on the medial surface (seen in the figures), so LPBA40 and the fill decide them.
  LPBA40's cingulate (no single lobe) is left to the fill.
- Fourth ventricle: no source label. Defined as CSF (SRI24 tissue map) between brainstem and cerebellum, below the
  tentorium, within 10 mm of the plane: 0.56 mL. Lateral and third ventricles come from tzo116plus; the tissue CSF
  map alone would also hold the CSF over the brain surface (282 mL).
- Corpus callosum: tzo116plus has only a 3 mm midline strip (1.6 mL). Widened to white matter within 10 mm of the
  plane at the strip's height: 8.2 mL.
- Sellar region: no source label. A box 10 mm each side of the plane, 10 mm in front of and behind the front-bottom tip
  of the third ventricle, 20 mm down from it (8.8 mL); it reaches outside the brain. A box, not the sella's outline.
- Brainstem and vermis have no side in the sources: split at the plane like everything else.
- Source faults: 9 label values in the tzo116plus map (21 voxels) have no name, and 7 names have no voxels. The 21
  voxels are treated as unlabelled.
Left and right: one midsagittal plane at x = 119.5 (voxels, RAS+), the plane that puts the fewest AAL left and right
voxels on the wrong side (385 of 1,016,350). Figures: `docs/figures/sri24_regions12_{axial,coronal,sagittal}.png`.

**D139. One orientation, and what "SRI24 space" means.**
Every volume is turned to RAS+ from its own header before anything is measured (`app/cgvm/orientation.py`): only
axis swaps and flips, no resampling. "SRI24 space" then means the atlas grid: after turning, the same shape, the same
voxel size and no oblique tilt, or the mask is refused (`GridError`). The origin is not compared: BraTS and the atlas
files store different origins for the same grid. Whether a BraTS file turned this way lies on the atlas voxel for
voxel cannot be proved by unit tests: `ml/atlas/check_alignment.py`, run by hand on one real case from `BRATS_DIR`,
compares the case's brain with the atlas brain as read and with front/back or up/down flipped (Dice). Left/right
cannot be checked by shape (a brain is nearly symmetric); it rests on the header, which the unit tests cover:
a blob on the left is "left", its mirror is "right", and the same anatomy stored in other axis orders gives the same
facts. A file with no recorded orientation (qform and sform codes 0): side cannot_verify, no regions, crossing
uncertain, no axial diameter; volume and 3D diameter are kept (as the facts card rule).

**D140. Mask facts rules** (owner's decisions; numbers in `app/cgvm/thresholds.py`, one place).
`mask_facts()` (`app/cgvm/mask_facts.py`) is pure and deterministic: no LLM, no randomness.
- Label schemes: BraTS 2021 (1 necrotic core, 2 edema, 4 enhancing; core = 1 + 4), BraTS 2023 (1 NETC, 2 SNFH,
  3 ET; core = 1 + 3), our nnU-Net Dataset501 (1 tumor core, 2 edema), binary (1 tumor). A label outside the
  scheme is refused; an empty mask raises `EmptyMaskError`.
- Measured part: the tumor core; the whole tumor if the core is under 1 mL or the mask is binary, with a note saying
  which and why.
- Regions, per region and per side, three zones: involved if at least 10% of the tumor or at least 1 mL is in it;
  not involved if under 1% is in it and the tumor is at least 5 mm from it; otherwise uncertain. The distance is
  measured from the tumor voxels outside the region to the nearest region voxel (voxel centres), so the "under 1%"
  part matters: a small separate island inside a region, with the rest of the tumor 5 mm or more away, is not
  involved; a small part attached to the rest is uncertain. Distances are searched up to 20 mm around the tumor;
  farther is reported as "more than 20 mm" (null).
- Evidence for each region and side: share and mL of the tumor in it, share in filled voxels, distance. Also the
  share of the tumor outside the atlas brain and in filled voxels overall.
- Side, in this order: midline if at least 50% of the tumor is in midline structures (corpus callosum, third and
  fourth ventricles, sellar region, brainstem, vermis), whatever its size; left or right if at least 90% is on that
  side; bilateral if each side has at least 1 mL (the owner's "real amount": the original bilateral rule, which
  answer 1 kept); otherwise cannot_verify.
- Midline crossing: yes if the smaller side has at least 1 mL or at least 10% of the tumor; no if under 1% is across
  and the larger side is at least 5 mm from the plane; otherwise uncertain.

**D141. Size: two diameters; a size claim is checked against both** (owner's decision).
The facts give the longest 3D diameter and the longest diameter within one axial slice, both between voxel centres
(a line of 10 voxels at 1 mm is 9 mm). In the next step a size claim counts as verified if it lies between the axial
and the 3D diameter, widened by 5 mm at each end (`size_claim_tolerance_mm`). The checker is not built yet.

**D142. scipy for distances and diameters.**
`scipy` (1.17.1) joins the backend: Euclidean distance transforms, convex hulls, the nearest-region fill. It ships no
type information, so mypy is told to accept its imports (`[[tool.mypy.overrides]]`); its results are turned into
typed numpy arrays where used. One call on the real map takes about 0.8 s for a 2 mL tumor (counts use only the
tumor's voxels; distances only a box around it).

## Phase 3 step 2: the real checker (2026-12-20)

**D143. The real checker, `cgvm-1`, beside the mock; the app still uses the mock** (owner's plan).
`backend/app/cgvm/checker.py`, `CgvmReportChecker`, the same `ReportChecker` interface as the mock. It reads the stored mask
in memory (gzip capped at 256 MiB unpacked), takes "orientation known" from its qform/sform codes, runs `mask_facts` once per
report and judges every claim the extractor finds; the worst status wins per sentence (D115), and the sentence text is built
as in the mock (contradicting evidence only; "the outline does not show the type" after a verified place). No LLM, no
randomness. It is listed in `registry.CHECKERS`; `DEFAULT_CHECKER` stays `mock-check-1` until the switch is decided.
Each claim keeps what it was judged on: `ClaimCheck.evidence` (`ClaimEvidence` in `app/reports/contract.py`, strict): the
text, measured part and its note, orientation known, per region and side the zone, share, mL, share in filled voxels and
distance (or "farther than 20 mm"), the side split, measured and accepted mL, both diameters and the accepted range, the
crossing fact, the share outside the atlas and in filled voxels. The mock and older reports leave it empty (null), so stored
reports still open. Not yet shown on the page or in the PDF (a later Verification page).
Volume: verified within 10% or 2 mL of the measured volume, whichever is larger (`thresholds.py`); size: between the axial
diameter and the 3D diameter, 5 mm wider at each end (D141). Hedged claims are judged like definite ones (D133). A negated
volume or size is cannot verify.

**D144. How a claim is judged: the six rules** (owner's answers to the plan).
1. A region with a side ("left frontal lobe") is judged on that side's zone of the region, not on the whole-brain side fact,
   so a correct "left frontal lobe" is not contradicted by a tumor in both hemispheres. A region without a side: both sides
   together. "Both frontal lobes": verified if both sides are involved, contradicted if either is not involved, otherwise
   cannot verify. Affirmed: involved verified, not involved contradicted, uncertain cannot verify; negated the other way.
2. A side alone, affirmed, against the side fact: the same side verified; left or right against the opposite side or
   bilateral contradicted; bilateral against left or right contradicted; midline against left or right contradicted;
   left, right or bilateral against midline, midline against bilateral, and anything against cannot_verify: cannot verify.
   "Not bilateral" and "not midline" read the table the other way.
3. A denied hemisphere ("no extension into the right hemisphere") uses the three zones for that hemisphere, with the
   crossing numbers: at least 1 mL or 10% there contradicts; under 1% there, the smaller side, and the tumor at least 5 mm
   from the plane verifies; otherwise cannot verify. The side fact cannot answer it: a "left" tumor may have up to 10% right.
4. A negated volume or size: cannot verify.
5. No recorded orientation: side, region and midline crossing cannot verify; volume is judged; a size above the 3D
   diameter + 5 mm is contradicted (no slice is longer than the 3D diameter), otherwise cannot verify (no axial diameter).
6. A mask that cannot be measured (not on the atlas grid, unreadable, empty, a label outside the scheme): every claim cannot
   verify, with the reason. No tumor, no stored mask, a 2D image: cannot verify as before; a 2D mask is never read.
Tests: `backend/tests/test_cgvm_checker.py`, 70, synthetic masks on the small test atlas, at least one per rule.

**D145. Follow-up: the stored mask keeps its labels when the real segmentation model arrives** (owner's decision).
Stored masks are 0 and 1 today (D72), so the checker measures the whole tumor and every claim's evidence says so
(`measured_part` "whole_tumor" with the note "The mask has no tumor core label; the whole tumor is measured."). When the real
segmentation model is integrated, the stored mask must keep its labels in the Dataset501 scheme (1 tumor core, 2 edema)
instead of 0/1, and the checker reads it with `Scheme.DATASET501`, so location and size use the tumor core as decided
(D140). D72 changes then: the mask is still uint8 on the image's grid, with values 0, 1 and 2; the viewer's overlay and the
facts card volume must say which part they show. Until then the whole tumor is measured.

## Phase 3 step 2: CGVM evaluation with injected mistakes (2026-12-20)

**D146. How CGVM is evaluated without doctor labels** (owner's plan).
`ml/evaluation/cgvm/eval_cgvm.py`: for each BraTS 2023 glioma case, correct sentences are written from its ground-truth
mask with radiologist conventions, not the checker's zones (side by majority, bilateral at 20% on the smaller side,
regions with 20% of the core, an untouched lobe, volume and 3D diameter rounded, crossing only when clear), and wrong
copies are made (wrong side, wrong lobe, volume off by 30% or more, size x 1.5 or axial x 0.5, flipped crossing,
flipped negation). `cgvm-1` judges each; counted per kind: caught, missed, cannot verify, no claim found. Runs on the
tumor core (BraTS 2023 scheme, as decided) and on the whole tumor (the app's 0/1 masks today, D145). Full rules:
`ml/evaluation/cgvm/README.md`.
It runs as a Kaggle CPU notebook, because the cases are in the owner's Kaggle output: `build_kaggle_script.py` packs
the script, unchanged copies of the backend modules and the atlas into one file (base64 zip with a SHA-256 and the
commit); `app.models` is replaced by a stub with only `InputType`, built from the real enum and tested against it.
Before any case is used, the first case's brain is compared with the atlas (D139) and the run stops if it looks flipped;
every case is also checked end to end (mask bytes through `check()`) against the shortcut used for the grid.
Backend additions for it: `CgvmReportChecker(scheme=...)` (default binary, the app is unchanged), `check_measured()`
and `mask_facts.restatus()` (re-judging measured facts under other thresholds, tested equal to measuring again).
What it shows and what it does not: the rules, extractor and thresholds on real tumor shapes. Truth and checker share
the atlas, so the atlas's anatomical accuracy is not tested; the templates are easier than LLM wording; with the 2 mL
floor a 30% volume error under about 6.7 mL is never caught (shown by tumor size in the summary).
Results committed: summaries and CSVs with case numbers from the seeded shuffle, no case identifiers.

**D147. Tuning rule, fixed before any run** (owner's decision).
20 tuning cases and 100 other test cases (sorted, shuffled with seed 20261220). On the tuning cases a grid of 288
settings (volume tolerance 10/15/20% and 1/2 mL, size tolerance 3/5/8 mm, involved 5/10%, not-involved distance 3/5 mm,
side 80/90%, bilateral 1/2 mL each side) is judged on the tumor core. Chosen: the most mistakes caught while correct
sentences wrongly flagged stay at or under 5%; ties go to the setting closest to the current defaults (sum of relative
differences), then to the first in grid order. If no setting meets 5%, none is chosen and the owner decides. The chosen
setting is recorded here before the test run; the test run is done once and reported as it comes out. Whether the app's
defaults change to it is a separate decision.

## Phase 3 step 2: CGVM tuning result (2026-12-20)

**D148. Chosen setting from the tuning run, recorded before the test run** (owner's run on Kaggle, D147 rule).
Tuning run on the 20 tuning cases (`MODE = "tune"`). Chosen by the D147 rule: setting 26 of the grid, which catches
170 of 179 injected mistakes (95.0%) and wrongly flags 1 of 129 correct sentences (0.8%) on the tumor core.
| Threshold | Chosen | Default |
|---|---|---|
| volume tolerance | 10% or 1.0 mL, the larger | 10% or 2.0 mL |
| size tolerance | 5 mm | 5 mm |
| involved | 10% (or 1 mL) | 10% |
| not involved: distance | 3 mm | 5 mm |
| side (left or right) | 90% | 90% |
| bilateral | 1 mL each side | 1 mL each side |
Only two values differ from the defaults (volume floor 1.0 mL, not-involved distance 3 mm; closeness 0.9). The defaults
caught 168 of 179. Grid index 26 was checked against the script's grid order (same values).
On the whole tumor (the app's 0/1 masks today), 41 of 129 correct sentences (31.8%) were wrongly flagged: measuring
the whole tumor where the report describes the core gives wrong contradictions. This confirms D145: the stored mask
must keep its label map so CGVM measures the tumor core.
`thresholds.py` is not changed yet; whether the app's defaults move to this setting is decided after the test run.
The test run (`MODE = "test"`, 100 other cases) uses this setting through `chosen_setting.json`, once.

## Phase 3 step 2: CGVM test result (2026-12-21)

**D149. CGVM test result on 100 unseen cases: run once, reported as it came out** (owner's run on Kaggle).
`MODE = "test"` at commit `cfc8561`, chosen setting of D148 (`chosen_setting.json`), 100 cases never used for tuning
(1251 found, none skipped; alignment Dice as read 0.925, flipped 0.671 / 0.806; end-to-end check: 0 mismatching cases).
Files in `ml/evaluation/cgvm/results/`: `summary_test.txt`, `cgvm_eval_test.csv` (and the tuning files of D148).
- Tumor core, chosen setting: caught 863 of 893 mistakes (96.6%), cannot verify 3.0% of mistakes; wrongly flagged
  2 of 639 correct sentences (0.3%), verified 94.5%, cannot verify 5.2%; no claim found 0.0%. Volume and size mistakes
  caught by tumor size: under 5 mL 23 of 24, 5-20 mL 120 of 120, 20-50 mL 156 of 156, 50 mL and over 100 of 100.
- Tumor core, defaults: caught 851 of 893 (95.3%).
- Whole tumor (the app's 0/1 masks today), chosen setting: caught 788 of 893 (88.2%); wrongly flagged 186 of 639
  (29.1%), mostly correct volumes and sizes judged against the larger whole tumor. This confirms D145.
Limitation: 2 of 172 wrong-side sentences were marked verified (cases 79 and 116). Both are the region form of the
wrong side, "right frontal lobe", for large left tumors (core 44.0 and 47.2 mL) of which 4.0% and 4.4% lies across the
midline, 1.6 mL and 2.1 mL in the right frontal lobe. That is at least 1 mL, so by D140 the right frontal lobe is
involved, and by D144 rule 1 a region with a side is judged on that side alone: verified. The evaluation called the
sentence wrong because under 5% of the core is on that side (`WRONG_SIDE_MAX_CORE_FRACTION`). In the same cases the
side-only wrong sentences were contradicted and the left region sentences verified. So the checker confirms that a
named region is involved, not that it is the main location: a report placing a large tumor in a lobe it only reaches
by a small extension passes. Nothing was changed for this (owner's instruction); the absolute 1 mL involvement rule is
what decides it.
The 2 correct sentences wrongly flagged are both side sentences of large tumors with a real share across the midline:
case 39, "left-sided", 83.8% left and 13.2 mL right; case 84, "right cerebral hemisphere", 89.5% right and 9.8 mL left.
The evaluation's convention calls them one-sided (the smaller side under 20%); the checker's side fact is bilateral
(neither side reaches 90%, each side has at least 1 mL), and D144 rule 2 contradicts left or right against bilateral.

## Phase 3 step 1: claim extractor on real LLM sentences (2026-12-21)

**D150. Held-out result of claim extractor v1.1 on real LLM sentences: run once, reported as it came out.**
`ml/evaluation/claims/claims_llm_test.jsonl`: 189 sentences from Ayesha's 38 LLM reports (89 with no claim), labelled
by the README rules before any extractor run (owner). Run once with `eval_claims.py` on the files of tag
`claims-extractor-v1.1` (commit `4d6bcbc`), exported unchanged with `git archive` and run from a temporary folder; since
the tag only `app/reports/contract.py` changed (the D143 evidence models, not used by the extractor). Labels not edited,
nothing fixed. Output: `ml/evaluation/claims/results_llm_test_v1.1.txt`.
- Detected and exact: location P 100.0%, R 92.1%, F1 95.9% (105 of 114); volume 100.0% (24); the set has no size or
  midline-crossing claims. All types: P 100.0%, R 93.5%, F1 96.6%.
- Per field: side and region R 92.1%, polarity and certainty R 93.5%; precision 100.0% everywhere.
- False alarms: 0 of 89 no-claim sentences.
The 9 mismatches are all missed claims, of two kinds:
1. "Midline" as a side without a region or lesion word after it (8): "A glioma is present on the midline." (6, two of
   them with "involving the cerebellum", where the cerebellum was found) and "Midline location." (2).
2. "Bilateral" without a lesion word (1): "Bilateral involvement is noted."
In the app such a sentence shows a dash ("no location claim") instead of a status, so a wrong midline or bilateral
claim in that wording would go unchecked. Not fixed: a fix needs new sentences to be judged fairly (as D135).

## Phase 3 step 1: claim extractor v1.2 (2026-12-21)

**D151. v1.2 reads "midline" and "bilateral" alone as side claims; its scores are not a fair score** (owner's decision).
v1.1 (tag `claims-extractor-v1.1`) keeps D150 as its reported result on real LLM sentences. v1.2 (tag
`claims-extractor-v1.2`) adds to the side-only patterns in `claims.py`, for the D150 misses:
- midline: "on the midline" (not "on the midline structures" or "on the midline shift", which are pressed on or blanked)
  and "midline location", "midline position", "midline localization"; "in the midline" and "is bilateral" were read already.
- bilateral: "bilateral involvement", "bilateral extension".
Negation and hedges act on them as on other side claims ("there is no bilateral involvement" is negated). Unchanged and
not part of this fix: "bilateral involvement of the frontal lobes" still gives a bilateral side claim and a frontal lobe
claim without a side, as v1.1 did, not one bilateral frontal claim.
Unit tests: 17 new sentences (13 side claims, 3 that must stay without one, 1 check), none from `claims_llm_test.jsonl`
(a test checks it). No label was changed.
Results, v1.2, after seeing these errors: not a fair score.
- Dev set (178 sentences): 100.0% P/R/F1 for every type and field; 0 false alarms in 22.
- Held-out set (464): 100.0% for every type and field; 0 false alarms in 51; 0 mismatches.
- LLM set (189, Ayesha's 38 reports): 100.0% for every type and field; 0 false alarms in 89; 0 mismatches.
Files: `results_dev_v1.2.txt`, `results_test_v1.2.txt`, `results_llm_test_v1.2.txt`. All three sets have now been used
to find errors; the next fair test needs new sentences labelled before the run.
Tag fix (owner's approval, 2026-12-21): `claims-extractor-v1.2` was first created and pushed by mistake on `85e9013`
(still v1.1 code), because the commit had failed a line-ending check and the tag command ran anyway. It was deleted
locally and on GitHub and created again on `254c954`, the v1.2 commit; checked on GitHub with `git ls-remote`.

## Phase 3 step 3: the real 2D models (2026-12-23)

Branch `phase3-real-2d`, from `main`. The owner's answers of 2026-12-23 are recorded in D152 to D159.

**D152. A long-lived inference process per worker; 2D goes to the real models, 3D stays on the mock.**
- The worker starts `app.worker.inference_server` once, at start-up, with the two model folders from
  `GATE2_MODEL_DIR` and `CLS4_MODEL_DIR`. It loads the models once (about 15 s, plus about 20 s to import torch on
  Windows) and then answers one picture at a time over stdin/stdout (`app.worker.inference_protocol`).
- Same hardening as the parsing child (D54): minimal environment, `python -E -s`, stderr discarded, a 8 GB memory limit on
  Linux, and 4 fixed CPU threads (results differ in the last digits with the thread count, so it is fixed).
- Timeouts: 600 s to start, 60 s per picture. A crashed or hung process is killed; the job fails with
  `worker_failed` and the process is started again on the next 2D job, at most once a minute.
- The parsing child no longer runs an analyzer for a 2D image: it cleans the upload and returns the cleaned image plus
  the 8-bit picture the models see (`picture`, at most 8192 px a side). The worker asks the inference process before it
  locks the scan row, so no lock is held while the models run.
- Routing (`app/inference/registry.py`, `ANALYZER_FOR`): 2D images (JPG, PNG, a single DICOM slice) to `gate2-cls4-v1`,
  3D volumes to `mock-1`. `GET /scans/analyzer` now answers per kind of upload (`image_2d`, `volume_3d`); the dashboard
  says that 3D scans still use the test model.
- Why a separate process: torch and the model files are never loaded into the worker that holds the database
  connection, a model crash cannot take the worker down, and the 35 s start is paid once, not per scan.

**D153. Model files are named and checked by a manifest; no fallback.**
- `app/inference/real2d/manifest.py` lists every file with its SHA-256, taken on 2026-12-23 from the files in `D:\models`
  (owner's answer 4: no checksum was recorded at evaluation time, so these are the reference from now on, not a proof that
  they are the evaluated files).
- Loading: SHA-256 first, then `torch.load(weights_only=True)` (no pickled code runs), then a strict `load_state_dict`
  into the timm architecture (`resnet18.a1_in1k`, 1 output; `convnext_tiny.fb_in22k_ft_in1k`, 4 outputs, 5 folds).
- The gatekeeper threshold and the temperature are read from `gate_results.json` (`threshold`) and `results.json` (`T`),
  and must lie within 0.0005 of the expected 0.998 and 0.611; anything else refuses to load.
- Any missing folder or file, wrong checksum, failed load or bad results file: the inference process reports the reason,
  and every 2D job fails with `model_unavailable` ("The analysis model is not available on this server. ..."). Never a
  made-up result, never the mock in its place.
- Every result stores the analyzer name, each model's name and version, and each file's name and SHA-256
  (`analyses.model_details`, D157); the result page names the models.

**D154. Preprocessing follows the training scripts exactly; the DICOM slice path is untested on real data.**
- Training scripts, committed as given: `ml/training/gate_kaggle.py`, `cls4_colab.py`, `prep2d_kaggle.py`.
- Gatekeeper: grey, PIL bilinear resize to 128x128, `Grayscale(3)`, `ToTensor`, `Normalize(0.5, 0.25)`; a brain MRI when
  the probability is at least the threshold.
- Classifier: `convert("RGB")`, `Resize((256, 256))`, `ToTensor`, ImageNet normalisation; per model the mean of the logits
  of the image and its horizontal flip (`torch.flip(x, [3])`, on the tensor), then the mean over the 5 models, then
  `softmax(logits / T)`. Confidence is the top probability, not rounded, so 0.6999 is never shown as certain.
- Class order `[glioma, meningioma, pituitary, no_tumor]`, checked by a test against the training script.
- A single DICOM slice is scaled to 8 bits with the training formula (0.5th and 99.5th percentile, `to_u8`), not min-max,
  after the same `rot90` as the IXI slices. No real DICOM slice was in the training or test data: marked untested.
- A colour JPG is read as grey for the gatekeeper and as three identical grey channels for the classifier, because the
  cleaned image is grey (D61). The training JPGs were grey MRI too, so nothing changes; noted only.

**D155. A 2D tumor result has no outline: `mask_file` is null** (facts-card contract change).
- There is no 2D segmentation model yet. `build_facts_card` and the analyzer check allow a 2D tumor result with
  `mask_file` null; a 3D tumor still needs a mask. The result page says "No outline: 2D segmentation not available yet."
  No outline is drawn or guessed.

**D156. A scan the gatekeeper refuses keeps its cleaned image and shows the score** (owner's answer 3).
- The scan is rejected with `not_brain_mri` and the facts card rule is unchanged (every field after `is_brain_mri` is null).
- The cleaned image is stored and served, so the user sees what was refused. The page shows "We could not confirm this is
  a brain MRI", the score and the threshold (score rounded down, threshold up, 4 decimals, so the two never look equal
  when the scan was refused), a request for specialist review and the disclaimer.
- No "analyse anyway" button: the classifier was never trained on what the gatekeeper refuses.
- The classifier is not run on a refused picture.

**D157. `analyses.model_details` (JSONB, migration 0008).** What the real analyzer reports beyond the facts card:
the files with their SHA-256, the gatekeeper probability and threshold, the temperature and all four probabilities.
Null for the mock and for older results. The API shows the files and the gatekeeper part (`analyzer.files`,
`analyzer.gate`).

**D158. Tests: random weights in CI, the real weights locally.**
- CI cannot hold the weights. `tests/test_real2d.py` builds the same timm architectures with random weights, writes them
  in the real file layout with their own manifest, and runs the real code path: checks, loading, preprocessing against the
  training transforms, flip and ensemble maths, temperature, threshold boundary, label order, facts-card rules, and every
  refusal (missing file, wrong checksum, wrong shapes, a pickle payload, a bad results file).
- `tests/test_inference_service.py` runs the process itself, with a fake and a random-weight server: start-up, timeouts,
  crashes, garbage replies, restart.
- `tests/test_real2d_local.py` runs the real files on synthetic pictures (shapes, refusals, determinism); skipped unless
  `RUN_REAL_MODELS=1`.

**D159. Benchmarks file and label.** `docs/benchmarks/phase1_offline_results.json` holds the offline results with the date
and notebook of each evaluation and the model files with their SHA-256. Every figure says: "Offline evaluation on held-out
test sets (date, notebook). The app runs the model files produced by that run; their SHA-256 is shown." (owner's answer 4;
never "checksums match"). The file check refuses an evaluation date after the recorded date and a chosen model without
its files. The limitations listed in the file include: the Cheng test set has no "no tumor" images; BRISC has no patient
IDs; the healthy slices (IXI) were resized to 512; evaluation ran in fp16 on a GPU, the app runs fp32 on a CPU.

**D160. Pillow CVE-2026-137940 is ignored in the CI audit, temporarily** (owner's decision, 2026-12-23).
Pillow 13.0.0 is the newest release and has no fix yet. The CI pip-audit step passes
`--ignore-vuln CVE-2026-137940`. Recheck weekly; remove the ignore as soon as a fixed Pillow is released (then update
the lock file to it). No other advisory is ignored.

## Phase 3 step 4: RAG integration, part A (retrieval) (2026-12-23)

**D161. The report search changes to v2, without the look-alike slot** (owner's decision).
- Test (`ml/rag/strict_retrieval_test.py`, given by the owner with `retrieval_rated.csv` and `retrieval_card_map.json`):
  the 28 retrieval questions and the report search of the 38 test cards, with the old search (v1, Ayesha's
  `search_for_card`) and the proposed one (v2). Each passage was rated 2 (useful), 1 (partly) or 0 (not useful).
- Rater: one independent rater (Claude in a chat, not a radiologist), blind to v1/v2. 145 (question or card search,
  passage) pairs rated, 104 different chunks; the same chunk can get a different rating for a different question.
- Scored once with `python strict_retrieval_test.py score retrieval_rated.csv`, rating rules unchanged; output in
  `ml/rag/strict_retrieval_results.json`. Card scores are weighted by how many of the 38 cards use each search.

  | Search | Cards | precision@4 | hit@4 | mean rating |
  |---|---|---|---|---|
  | v1 | 33 tumor cards | 0.167 | 0.667 | 0.917 |
  | v2 | 33 tumor cards | 0.561 | 1.000 | 1.447 |
  | v1 | all 38 | 0.145 | 0.579 | 0.796 |
  | v2 | all 38 | 0.487 | 0.868 | 1.257 |
  | questions (v1 search) | 28 | 0.196 | 0.607 | 0.750 |

- The decision uses the 33 tumor cards: a no-tumor report gets no background (the prompt asks for none), so its
  passages are never used.
- v2: a richer query per tumor type (`TYPE_QUERY`), topics tumor type + who2021 + reporting + general, no anatomy topic
  (lobe passages invite region words into the background, which must never name one).
- The look-alike slot of v2 for uncertain cards is removed: in all 3 uncertain searches it returned a title page,
  rated 0. Without it an uncertain card gets the same 4 passages as a certain card of its type, and those were rated.
- Never add the tumor's side or region to a search query: the query depends only on the tumor type (and no tumor).
- Honest limits: one rater, who is not a radiologist; v2 was designed after looking at v1's passages and was chosen on
  the same items it was scored on, so 0.561 is not a held-out score. The junk-chunk filter (D164) changes the index
  after this test, so passages that move up after it were never rated.
- Scorer fixes, no change to the rating rules: it reads a comma- or tab-separated file (the rated file is
  tab-separated), prints the tumor-cards-only lines, and its docstring says 28 questions (it said 29).
- Credit: Ayesha Tariq built the RAG package (PR #19: index, hybrid search, prompt, checks, 38 test cards). The strict
  retrieval test, the rating and the integration are by Zukhrof Naveed with Claude.

**D162. The frozen prompt stays; the app writes its own fixed lines** (owner's decision).
- `build_messages()` stays exactly as in PR #19 (fingerprint `5d3b76e0b6f6`, `ml/rag/PROMPT.md`), so the app's results
  can be compared with Ayesha's 38-card run.
- The prompt asks for "Uncertain, specialist review recommended." and, for every `cannot_verify` card, "The location
  cannot be determined from a single image." (wrong for a 3D scan without recorded orientation). The app's code replaces
  both with its own exact wording ("Uncertain — specialist review recommended"; the 3D sentence of the mock writer),
  whatever the LLM wrote.

**D163. Owner's answers for part B (integration)** (2026-12-23).
- Fallback: when the LLM writer fails (Ollama down, timeout, invalid JSON after one retry) the mock writer writes the
  report, labelled as a fallback, and never with the deliberate wrong side (D109). That fault stays only for tests and
  the checker demo.
- One copy of the code: search, prompt and checks move to `backend/app/rag/`; Ayesha's scripts in `ml/rag/` stay
  runnable as thin wrappers that import it (credit and reproducibility).
- No tumor: "No tumor detected by the model." at the end of Findings; "A normal result does not rule out small lesions
  or lesions visible only on other sequences." and "Specialist review is required." in the Impression. Written by the
  app, never by the LLM; no background.
- The report process's "only the local Ollama" rule is enforced in Python (loopback-only host, socket guard). On
  Windows an OS-level block needs an admin firewall rule: the steps are documented, nothing is changed on the system.
- The 38-card run reports the raw LLM numbers and the final numbers after the app's rules separately; the time of a
  second worker is measured.

**D164. Junk paragraphs are dropped before chunking** (owner's OK 2026-12-23; index rebuilt the same day).
- Why: in the strict retrieval test 50 of 112 question passages were useless (title pages, author and affiliation
  lists, reference lists, table fragments, licence text). The existing "References" heading cut misses many reference
  lists (headings that are not a block of their own, running headers like "Bink et al. Structured Reporting").
- How (`junk_kind()` in `ml/rag/build_index.py`): each paragraph block is classified before chunking, not each chunk,
  because a chunk often holds useful text and junk together (a conclusion followed by the first references, a page with
  a licence footer); dropping whole chunks would lose the useful half. Signals per 100 words: citation patterns,
  affiliation words, licence and declaration words, share of number-like tokens. Blocks of 60 words or more need
  stronger evidence. Thresholds were set by looking at the passages; the ratings were only read to check that useful
  passages survive (none was changed).
- Effect: 1120 blocks dropped (22,446 words); 728 -> 668 chunks. The 27 passages rated useful keep 96% of their text.
- `python build_index.py --junk-report` lists every kind with examples.
- Chunk ids are renumbered by the rebuild, so a report stores each source's title, year and page, not only its id.
- Rebuild: 40 papers, 728 -> 668 chunks (words per chunk min 121, average 415, max 585), 1120 blocks dropped as
  proposed (reference 472, title/affiliation 254, table 244, licence/declaration 150).
- Check after the rebuild (owner's request; no re-rating, ratings only read): every search that produced a passage
  rated 2 was run again on the new index, and each rated-2 text was looked for in the new top 4 by text overlap (share
  of its 8-word runs found in a new chunk, at least 0.5; ids changed).
  - All 27 rated-2 passages are still in the index (26 of them with 0.6 or more of their text, most 0.99).
  - v2 card search (the app's search; an uncertain card gets the same list): 4 of the 7 rated-2 passages are still in
    the top 4. Each tumor type lost one: glioma chunk_0576 (now 5th), meningioma chunk_0572 (now 5th), pituitary
    chunk_0534 (still 3rd in the keyword ranking, but two other chunks of the same paper now rank above it, and a paper
    may fill at most 2 slots). Their slots went to passages never rated: glioma a general tumor-imaging page
    ("Magnetic resonance imaging of primary adult brain tumors", p2); meningioma a figure caption (Dural masses p17,
    names "left parietal region": a background sentence copying it would be dropped by the place-word check);
    pituitary a methods/table passage and a treatment passage, and a third chunk once rated 0 or 1 moved up.
  - All searches together: 20 of the 27 rated-2 passages are still in the top 4 of a search they were rated in. The 7
    that dropped out: the 3 above and 4 from question searches (q06 chunk_0481, q12 chunk_0535, q15 chunk_0332, q25
    chunk_0645; chunk_0534 also left q14). chunk_0482 left q07 but is still in the v2 meningioma list.
  - In the rated v2 lists 7 of 12 tumor-card slots were rated 2 (certain cards). After the rebuild 4 of 12 are known
    to be rated-2 texts and 4 are unrated, so the v2 precision@4 of 0.561 (D161) no longer describes the rebuilt index;
    what it is now is not known without rating the new passages.
  - The same check run on the old scripts and on the shared code of A5 gave identical output, so the move to
    `backend/app/rag/` changed nothing in the search.
- Owner's answer to the open question (2026-12-23): keep the filter, also drop figure and table captions, rebuild once,
  and have the independent rater score the new card searches blind. Part B waits until that score is recorded here.
- Captions (`JUNK_CAPTION`, checked after the other kinds so the 1120 blocks above keep their kind): a block that
  starts with "Fig." / "Figure" / "Table" and a number, followed by caption punctuation, a capital letter or a panel
  letter ("Figure 3.", "Fig. 5 Patient", "Fig. 4 a Sagittal", "Figures 1A-B. Five-year-old"). Most describe one
  patient and name a side or lobe (the "left parietal region" caption in the v2 meningioma top 4). Body text that
  starts with a reference and a lowercase verb ("Table 2 shows ...", "Figure 4 shows ...") is kept; 2-3 word stubs
  ("Table 1. Continued") are page leftovers and stay as before.
- Rebuild: 1503 blocks dropped (caption 383, reference 472, title/affiliation 254, table 244, licence/declaration
  150; 40,845 words); 668 -> 614 chunks (words per chunk min 70, average 418, max 585). Chunk ids renumbered again.
- Rated-2 passages (ratings only read, nothing rated): 23 of 27 are still in one new chunk with 0.5 or more of their
  text. The 4 below lost their single-case caption text, as the rule intends: chunk_0481 (Meningioma_08 case
  captions; 0.09 of its text left anywhere), chunk_0532 (0.49), chunk_0535 (0.36), chunk_0576 (0.57 across chunks,
  0.49 in one). Ids are the rated (728-chunk) ids. The rater had rated these case-caption passages 2.
- `python strict_retrieval_test.py run` on the rebuilt index first gave 156 rows (dc4185b4f83b), but its v2 was still
  the A2 version with the look-alike slot and a no-tumor search. Before any rating (owner's request) the test's v2
  became the app's own search: `search_card` imported from `backend/app/rag/search.py`, so the two cannot drift; v1
  stays as the record. Run again: `retrieval_for_rating.csv`, 140 rows (112 question, 16 v1 card, 12 v2 card
  passages; 102 chunks), fingerprint a92f1f733c1a. v2 gives no-tumor cards no passages (the app writes no
  background), so its "all 38" line covers the 33 tumor cards. The card map now has keys `v1|<type>` and `v2|<type>`;
  the A2 map for `retrieval_rated.csv` is in git history (26ed781).
- Result (A7, 2026-12-23): rated blind by the same kind of independent rater (Claude in a chat, not a radiologist),
  rules unchanged; `retrieval_rated.csv` replaces the A2 file (the A2 file is in git history, commit 14840f0). 140
  rated rows (the same 140 rows and ids that went out; one text differs only by invisible characters), 102 chunks;
  ratings 25 x 2, 61 x 1, 54 x 0. Scored once with `python strict_retrieval_test.py score retrieval_rated.csv`
  (`ml/rag/strict_retrieval_results.json`, the A2 results are in git history).

  | Search | Cards | precision@4 | hit@4 | mean rating | rated 0 |
  |---|---|---|---|---|---|
  | v1 | 33 tumor cards | 0.053 | 0.212 | 0.667 | |
  | v2 (the app's search) | 33 tumor cards | 0.364 | 1.000 | 1.258 | 0.106 |
  | v1 | all 38 | 0.046 | 0.184 | 0.579 | |
  | questions (v1 search) | 28 | 0.179 | 0.464 | 0.795 | 43 of 112 (50 of 112 before the filters) |

  v2's "all 38" line equals its tumor-only line (no-tumor cards get no passages). v2 lists: glioma 1, 1, 2, 2;
  meningioma 1, 2, 1, 1; pituitary 0, 1, 2, 0.
- Decision (owner, 2026-12-23): keep v2 and both filters (references / affiliations / licence / tables, and
  captions).
- Honest record: v2 precision@4 for the tumor cards fell from 0.561 (D161, before the filters) to 0.364; hit@4 stays
  1.000, so every tumor type still gets at least one useful passage. Why: useful caption text was removed by design
  (single-case captions name sides and lobes), and the passages that replaced it were mostly rated 1. The two numbers
  come from two rating sessions: of the 12 v2 passages, 2 texts were also rated in A2 and got the same rating (1 and
  0); the other 10 are new texts (chunk borders moved), so the change mostly reflects different passages, but
  variation between sessions cannot be ruled out. v1 fell too (0.167 to 0.053). The limits of D161 still apply: one
  rater, not a radiologist; v2 was designed on the items it was scored on.
- Pituitary is the weakest list (two passages rated 0). Filed as a later improvement in `docs/progress.md`; no change
  now.

## Phase 3 step 4: RAG integration, part B (2026-12-23)

**D165. Owner's answers to the Part B questions** (2026-12-23; the questions are in `docs/progress.md`).
1. Background and sources (B3), approved. The report gains `background` (at most 2 sentences) and `source_details`
   (id, title, year, page), empty for older reports. Shown as "Background from the reference library" under the
   Impression; each background sentence shows its source (title, year, page). Extra rules:
   - A background sentence must contain no side, hemisphere, lobe or region word. Every background sentence goes
     through the same claim extractor as the report (`app/reports/claims.py`); one with any location claim is
     dropped and logged (the kind of drop only, never the text), never shown.
   - A no-tumor report has no background at all (only the fixed caution sentences of D163).
   - How (B3): the extractor alone misses "cerebral hemispheres", "often bilateral" and "a lobe", so the check is
     `names_place_word` (`app/reports/claims.py`): a location claim of the extractor, or any side, hemisphere, lobe,
     region or midline word in any use. It also drops pituitary sentences that say "sellar"; that is the rule.
     The page and the PDF add one line under the heading: "General knowledge about this tumor type, not a finding
     about this scan. These sentences are not checked against the tumor outline."
2. Fallback label (B4), approved: the stored report records `fallback` with a fixed reason code; the page and PDF
   say "Written with fixed sentences because the local language model was not available." The fallback (mock)
   writer is fixed now, since it stays as the fallback: for a 2D image it no longer says "A tumor is outlined in the
   scan." but "A tumor is detected; no outline is available for a single 2D image."
   - How (B4): the notice shown is titled "Written without the language model" and reads "The local language model
     could not write this report, so it was written with fixed sentences from the scan result. It has no background
     from the reference library." It covers every fallback reason (model not reachable, an invalid reply twice, a
     report the app refused, the library missing or not matching), so it does not say only "not available".
3. The app drops ChromaDB and ranks by exact cosine similarity in numpy (B2), approved. Reason: one file instead of a
   database folder, no ChromaDB and its dependencies in the backend, and exact instead of approximate search; on the
   614-chunk index it returns the same top 4 and the same 20 vector candidates in all 31 test searches (checked
   read-only). Conditions:
   - The vectors file stores the embedding model name and the fingerprint of the chunk file; the app refuses to load
     it if either does not match.
   - The vectors and chunk files hold paper text: git-ignored, never committed, built locally by `build_index.py`.
   - CLAUDE.md's stack line says so, with the reason; the change is noted for the SDS document.
4. B1 follow-up: a model name containing ":cloud" (an Ollama cloud model, which would send the prompt off the machine)
   is refused at start-up and on every request, with a test. Ollama also names cloud models with a "-cloud" tag
   ("gpt-oss:120b-cloud"), which ":cloud" alone misses, so a name whose tag (after the last colon) contains "cloud"
   is refused too; a model whose base name only contains the word ("cloudy-model:7b") is not.
5. Firewall rule: not done; the in-code guard is enough. Removed from the to-do list; the note stays.
6. Real-model test: the owner limits Docker's memory and runs it later. The code never stops Docker.
Then B2, B3, B4 in order, a commit and a checkpoint after each; stop and report before B5.

**D166. Paper text removed from the history of `phase3-rag-integration`** (2026-12-23, approved by the owner).
- Why: `ml/rag/retrieval_rated.csv` (committed in A1-A3 and A7) holds passages of the copyrighted papers in the
  reference library, the same text that is never committed in `chunks.jsonl` and `vectors.npz` (D165). Untracking it
  (commit "Keep the retrieval rating files out of git") left it in the branch history.
- What: only this branch, which is not merged, has no pull request and no forks. Every commit since `main` was
  rewritten with `git filter-branch --index-filter` so that `ml/rag/retrieval_rated*.csv`,
  `ml/rag/retrieval_for_rating.csv` and `ml/rag/retrieval_card_map.json` (ids only, removed too for consistency)
  never appear. Every other change, message, author and date is identical; this was checked commit by commit by
  comparing each tree without those files. `main` and other branches were not touched.
- Heads: old `8d871f3`, rewritten `53de654`; this record is the next commit on top. A local backup branch
  `backup/rag-before-clean` (at `8d871f3`) is kept and never pushed. The files stay on the owner's disk, git-ignored.
- Pushed once with `git push --force-with-lease origin phase3-rag-integration`. The remote branch had only reached
  `8e62640` (A4-A5), so the passages of `5188009` (A1-A3) had been on GitHub; GitHub can keep unreferenced commits
  reachable by their id for a while, which only GitHub support can purge.

**D167. B6 real run of the 38 synthetic cards on the owner's laptop** (2026-12-23; full result in `docs/b6_real_run.md`).
- How: every card through the app's own path (`make_writer` with `REPORT_WRITER=rag-report-1`, then `build_report` with
  the default checker `mock-check-1`), prompt and rules unchanged (fingerprint 5d3b76e0b6f6), the app's 180 s limit per
  model call. CPU only (Intel i5-8365U, no GPU), Ollama 0.40.25 on 127.0.0.1, `llama3.1:8b` and `nomic-embed-text`.
  Script `ml/rag/real_run.py`; raw replies kept locally in `ml/rag/real_run/` (git-ignored).
- Result: the B1 real-model test passed (32 s). 6 of 38 reports were written by the model (all 5 no-tumor cards and
  1 of 33 tumor cards); 32 fell back to the labelled fixed sentences, all because the model call passed 180 s. No
  retries. Of 20 sentences the model wrote in the 6 reports, 19 were kept; 2 background sentences were kept, each with
  its source; 0 sentences were marked contradicted (over 6 model-written reports only).
- One diagnostic call outside the run (c03 with a 900 s limit): a tumor card needs about 378 s here, so the 180 s limit
  cannot be met on this laptop. Not done: changing the prompt, the rules or the limit to improve the numbers.
- Noted, not changed: a no-tumor background sentence is removed without a drop-log entry (c20); a kept background
  sentence can be medically too general ("Typically, gliomas are high-grade and aggressive tumors.", c01): the rules
  check place words, format and citation, not truth.
- Open for the owner: how to get tumor reports written in time (a longer limit, a faster machine or GPU, or a smaller
  model, which would change D163), then run B6 again. The run summary waits for the owner's review before any push or PR.

**D168. B6 follow-up: the timed run moves to a GPU laptop; timeout, keep-alive and the B6 findings** (2026-12-23,
owner's decision).
- Why: the slow speed in B6 (D167) is this laptop's CPU, not the app. The timed 38-card run is redone by Ayesha on her
  laptop (RTX GPU, 4 GB) with `docs/ayesha_b6_run.md`; it is not run again here. `llama3.1:8b`, the prompt and the
  rules stay as they are (fingerprint 5d3b76e0b6f6), apart from the points below.
- `REPORT_LLM_TIMEOUT_S` default 180 -> 600 s (config and `.env.example`). Past it the report is still written with
  the labelled fixed sentences.
- Every request to Ollama sends `keep_alive` "30m"; the worker loads the report model once at start-up, in a
  background thread so scans are not held up (`LocalOllama.warm`, `LlmReportWriter.warm`). The warm-up sends the
  reports' `num_ctx`, because Ollama loads the model again when a request asks for another context size. A failed
  warm-up is logged; the first report then waits for the model.
- Context size, measured on the 614-chunk library: the longest tumor-card prompt is 3,275 tokens (c08, 15,096
  characters; the shortest is 13,465 characters, c23), counted by Ollama with an 8,192 window so nothing could be cut.
  The model's own limit is 131,072; the app sets `num_ctx` 4096 explicitly (unchanged). The longest of the 44 earlier
  model replies is about 150 tokens, so prompt and reply fit with about 670 tokens to spare: `num_ctx` stays 4096 and
  the fingerprint does not change. A larger window would also need more GPU memory, which a 4 GB card lacks.
- Drop log: every dropped sentence is logged with its rule, kind only, never text. New: background in a report
  without a tumor ("background: no tumor", plus "bad_id" for a passage the model never got, as in c20, or "no_id"),
  and every background sentence past the second (before, only the first was logged).
- Background support: a background sentence is kept only if at least 60% of its content words (4 letters or more,
  stop words ignored) are in the passage it cites; otherwise it is dropped and logged "unsupported_background". The
  check existed (PR #19) as "weak_support"; it is renamed and tested (a sentence "gliomas are high-grade and
  aggressive" against a passage that does not say it is dropped; 60% exactly is kept).
- Known limit, found while doing this: word overlap cannot see a qualifier moved into the claim. The c01 sentence
  "Typically, gliomas are high-grade and aggressive tumors." has 5 of 5 content words in its passage (chunk_0043:
  "high-grade gliomas (HGGs) are among the most aggressive ..."), so it is still kept. Not changed (the rules stay as
  they are); a possible check, for the owner to decide: a qualifier written before the tumor word in the passage
  ("high-grade gliomas") must stay before it in the sentence.
- Every kept model sentence ends with a period: "!", ";", ":" or "," at the end becomes ".", a missing period is
  added, a question is dropped ("not a valid sentence"). The app's uncertain label ("Uncertain — specialist review
  recommended", CLAUDE.md wording) is not a model sentence and is left as it is.
- Quick check here, once (not a timed run): c01 written by the model in 395.7 s (one call, 393.0 s), 8 sentences
  kept, 2 background kept (the same two as in B6); c20 (no tumor) written by the model in 36.2 s, 2 kept, it wrote
  no background this time. No fallback, no retry, 0 contradicted. Raw replies in `ml/rag/real_run/check/`
  (git-ignored). The warm-up was skipped in this check (the run script's recording wrapper lacked `warm`; fixed and
  then tested against the real Ollama: loaded, same context size, expiry 30 minutes ahead).

**D169. Background must keep the passage's qualifiers and generalising words; the reply is capped** (2026-12-23,
owner's decision on the D168 weak spot). No change to the prompt text or the model.
- Qualifier rule: when the passage sentence a background sentence comes from writes a qualifier before a tumor word
  ("high-grade gliomas", "atypical meningiomas", "large pituitary adenomas"), every mention of that tumor word in
  the background sentence must have one of those qualifiers before it (at most two words between); otherwise the
  sentence is dropped and logged "qualifier_lost". Qualifiers: high/low/lower/higher-grade, (WHO) grade 1-4 or I-IV,
  atypical, anaplastic, malignant, benign, large, giant, small, pediatric, childhood, adult, recurrent, diffuse,
  invasive, (non-)functioning, (hormone-)secreting, IDH-mutant, IDH-wildtype. Tumor words: glioma, glioblastoma,
  astrocytoma, oligodendroglioma, meningioma, adenoma, macroadenoma, microadenoma (singular or plural). The PR #19
  check (a qualifier of the source sentence missing from the background sentence) now logs the same name; it was
  "lost_qualifier".
- Which part of the passage: the source sentence (the passage sentence sharing the most content words; on a tie,
  every tied sentence), not the whole passage. Checked on the test passage: with the whole passage, "Typically,
  gliomas show heterogeneous enhancement." would be dropped although it copies the passage's first sentence,
  because "low-grade gliomas" appears in its second. The tie rule was added because "gliomas show no enhancement"
  matched both sentences equally and the first one, without "Some low-grade", was taken.
- Generalising words (typically, usually, generally, commonly, often, most, all, always, never) are allowed in a
  background sentence only if the cited passage uses the same word; otherwise dropped, logged "overgeneralised".
  The opening "Typically" is not counted: the frozen prompt requires every background sentence to start with
  "Typically" or "In general" (D162), so counting it would drop nearly every sentence. "Typically" later in the
  sentence counts.
- On the real passage (chunk_0043, local library): c01's "Typically, gliomas are high-grade and aggressive tumors."
  is now dropped ("qualifier_lost"); "Typically, high-grade gliomas are among the most aggressive primary brain
  tumors." is kept. A test checks both when the local library is present and skips otherwise (CI); synthetic tests
  cover the rules everywhere. c01's second sentence ("In general, gliomas are difficult to treat ...") is still
  kept: its source sentence says "these tumors", which refers back to high-grade gliomas; a word rule cannot
  resolve "these".
- num_predict 400 in the model options: the longest prompt (3,275 tokens, D168) plus 400 is 3,675, under num_ctx
  4096. Replies so far are at most about 150 tokens; a reply cut at 400 would be invalid JSON, asked again once,
  then the labelled fallback. Because the fingerprint covers the model options, it changes from 5d3b76e0b6f6 to
  52d919ef151c (the prompt text is the same). A library built from other PDF copies could make a longer prompt; the
  prompt length is not checked by the app.
- Prompt length guard (owner, 2026-12-24): every prompt is counted before it is sent. Over 3,696 tokens (num_ctx 4096
  minus num_predict 400, `MAX_PROMPT_TOKENS`) the lowest-ranked passage is left out and the prompt counted again,
  as often as needed; each time the writer logs "prompt_trimmed" with the count (numbers only). A prompt that does not
  fit even without passages, or cannot be counted, is never sent: the report falls back ("model_unavailable", the
  existing label). Background may cite only passages that were sent; one citing a left-out passage is "bad_id".
- How it is counted: Ollama has no counting endpoint, and letting the model read the prompt takes minutes on a CPU.
  `app/rag/tokens.py` rebuilds the model's own tokenizer (byte-level BPE, "llama-bpe") from the vocabulary and merges
  the local Ollama gives (`/api/show`, verbose; nothing of it is stored in the repo) and adds the llama3.1 chat
  template's fixed tokens. No new package. It matches Ollama's own count exactly: c08 3,275 = 3,275, c20 401 = 401,
  a short prompt with accents, symbols and blank lines 42 = 42 (opt-in test `test_the_count_is_ollamas_own`). Another
  tokenizer or chat template is refused (not counted, not sent).
- Correction to D168: counted in tokens, the longest of the 38 prompts is c16 with 3,311 (c08 is the longest in
  characters, 3,275 tokens). With the rated library no prompt is trimmed.
- `real_run.py` prints the library's chunk count and stops before running anything if it is not 614 (the rated
  library, D164); it also records each card's prompt tokens as sent and the number of trims.

**D167 addendum. B6 on Ayesha's GPU laptop** (2026-12-24, numbers from the owner). i7-12650H, RTX 3050 Ti 4 GB,
llama3.1:8b split 58% CPU / 42% GPU, 2.8 of 4 GB VRAM used. 38 of 38 reports written by the model, 0 fallback,
median 25 s per card. Her stored replies are not on the owner's laptop (her guide asked for `summary.json` only),
so the offline re-check of D170 waits for her run folder.

**D170. Rules after the review of Ayesha's 38 reports** (2026-12-24, owner's decision). No prompt or model change
(fingerprint stays 52d919ef151c).
1. Uncertain result (`uncertain` true): a model sentence that names the tumor type (glioma, glioblastoma,
   meningioma, pituitary, adenoma) is dropped, logged "tumor type stated as fact (uncertain)", even a hedged one
   ("The appearance suggests a glioma."), so that only the app's wording remains: "The appearance suggests a <type>
   (model confidence N%)." in the findings and "The result suggests a <type>." in the impression, after the
   uncertain label. Low confidence is never shown as final (CLAUDE.md). Tested on c07, c16, c21, c26, c34, c36.
   A certain result keeps the model's type sentence.
2. Background faithfulness:
   a. Two-way match: a background sentence is kept only if one sentence of the cited passage holds at least 60% of
      its content words and it holds at least 60% of that sentence's content words; else "loose_match". In
      practice a background sentence must stay close to one source sentence: a short summary of a long sentence is
      dropped (the D169 "faithful" summary of chunk_0043 is now dropped; the source sentence itself, opened with
      "Typically," is kept).
   b. Refers back: dropped when its source sentence (the passage sentence sharing the most content words; on a
      tie, every tied one) contains these, this, such, those or they; "refers_back". The glioma "difficult to
      treat" sentence ("these tumors ...") is dropped.
   c. Subset to general: the qualifier rule (D169, "qualifier_lost") now also knows the narrowing words cystic,
      solid, necrotic, hemorrhagic, calcified, (non-)enhancing, aggressive, multiple, residual, metastatic,
      incidental, (a)symptomatic, and the general nouns tumor, lesion, neoplasm, mass beside the tumor types:
      "cystic pituitary adenomas ..." -> "pituitary adenomas often present as cystic masses" is dropped (here also
      "overgeneralised" for "often" when the passage lacks it, and "loose_match").
   d. Place words (all checks that use them: background, 2D or unknown-orientation findings, no-tumor findings):
      convexity/convexities, falx, falcine, tentorium/tentorial, skull base, sella/sellar, parasellar, suprasellar,
      intrasellar, cavernous sinus, cerebellopontine, olfactory groove (c24's background is dropped).
3. "pituitary" alone in a model sentence becomes "pituitary tumor" ("The tumor is a pituitary." -> "The tumor is a
   pituitary tumor."); "pituitary adenoma", "pituitary gland" and similar stay.
4. Duplicates: on a 2D image every model sentence about volume is dropped (the app adds "The volume cannot be
   measured on a 2D image."); within a section, a model sentence that repeats an app sentence or an earlier
   sentence (same words after leaving out words like "is", "seen", "present", "identified", or at least 75% of
   words shared, never with a different number) is dropped, "duplicate"; the app's own sentence is kept.
   "No tumor is seen." and "No tumor is present." both give way to the app's "No tumor detected by the model."
5. `ml/rag/recheck_replies.py`: today's rules applied to the stored replies of a run, without the language model
   (the search runs again with the embedding model; the query depends only on the tumor type). Per card: sentences
   removed and added, rules, background before and after, contradicted. On the 6 model-written reports of the CPU
   run (D167): all 6 change; both c01 background sentences dropped (loose_match + qualifier_lost; loose_match +
   refers_back); the model's "No tumor is seen." dropped as a duplicate in the 5 no-tumor reports; 0 contradicted.
   Ayesha's 38 replies: waiting for her run folder. `real_run.py` now stores each card's passage ids, and the
   re-check warns if the search finds other ones.

**D167 addendum 2. Ayesha's rerun with the D170 code** (2026-12-24, her run folder `ml/rag/real_run/gpu`, git-ignored).
Same laptop. Settings as printed: fingerprint 52d919ef151c, timeout 600 s, num_ctx 4096, library 614 chunks, model
warmed in 13.8 s. 38 of 38 written by the model, 0 fallback, 1 retry (invalid JSON once), median 25.4 s, slowest
84.6 s, fastest 3.7 s, 15.6 min in all. Longest prompt 3,311 tokens, 0 trimmed. 229 model sentences, 136 kept,
96 added by the app; 16 background sentences kept; 0 contradicted.

**D171-RAG. Subject rule, "them", and "It"/"This" after a dropped sentence** (2026-12-24, owner's decision; "-RAG"
because D171 onward is used on the 3D branch). No prompt or model change (fingerprint stays 52d919ef151c).
Two of the 16 background sentences of the rerun were still unfaithful:
- c16 "Typically, gliomas are high-grade gliomas (HGGs) that are among the most aggressive ...". Its source
  sentence (chunk_0043) is about high-grade gliomas. D169's qualifier check passed it because it pools every
  "glioma" of the sentence: the later "high-grade gliomas" covered the bare subject "gliomas".
- c13, c29, c31, c32 "In general, pituitary adenomas often present as cystic masses, and approximately half of them
  have a fluid-fluid level within the cyst, reflecting hemorrhage." Its source sentence in chunk_0447 (printed
  locally, not copied here: paper text stays out of the repo) says that about half "of them" have a fluid-fluid
  level; the sentence before it says that macroadenomas often present as cystic masses, in the paper's section on
  one subtype (somatotroph adenomas). So the source is about macroadenomas of one subtype, and "them" points back to
  them; it says nothing of pituitary adenomas in general. The refers-back list of D170 did not have "them".
Rules (app/rag/checks.py, app/reports/llm_writer.py):
1. Subject rule: the subject of a background sentence (the words before its first verb or frequency word, after
   the last comma, without the opening "Typically,"/"In general,"; with no such word, the words up to a tumor word
   among the first six) must have the same tumor word and the same qualifiers as the subject of its source sentence
   (every tied best sentence); else "subject_mismatch". "Gliomas" for "high-grade gliomas", "pituitary adenomas"
   for "macroadenomas" and "large high-grade gliomas" for "high-grade gliomas" are dropped. A source subject without
   a tumor word ("Approximately half of them") is left to the refers-back rule. "X are <qualifier> X" ("gliomas are
   high-grade gliomas") is dropped as "redefinition".
2. Refers back also on them, their, it, its in the source sentence. The pituitary sentence is dropped
   ("refers_back"); a version without the "half of them" part is dropped as "subject_mismatch".
3. In findings and impression, a kept model sentence that opens with "It" or "This" right after a dropped sentence
   is written about "The tumor": "It is located in the cerebellum." -> "The tumor is located in the cerebellum."
   (also "This tumor/mass/lesion ...", and "This is/shows/suggests ..."). "This" + another noun ("This finding is
   common.") cannot be rewritten safely and is dropped, logged "points to a dropped sentence"; so is any "It"/"This"
   after a dropped sentence in a report without a tumor. The app's own "It involves the <region>." is unchanged: it
   always follows the app's or a kept sentence about the tumor, and the CGVM tests and the page use that wording.
4. `recheck_replies.py` now replays the passages the run sent (`passage_ids`) instead of searching again: the
   pituitary search ranks chunk_0447 4th on Ayesha's GPU laptop and chunk_0461 on the owner's CPU (a near tie of
   the embeddings on two machines), so a repeated search turned her pituitary sentence into a false "bad_id". With
   her passages, the D170 code reproduces all 38 of her reports exactly (0 changes). Runs without `passage_ids`
   are searched again as before.
Re-check of her 38 replies with these rules: 6 change, 32 unchanged. c13, c29, c31, c32 lose the pituitary sentence
(refers_back); c16 loses the high-grade-glioma sentence (redefinition, subject_mismatch); c26 "It is located in the
cerebellum." (after the dropped "The tumor is a meningioma.", uncertain) becomes "The tumor is located in the
cerebellum.". Background 16 -> 11: the meningioma sentence in 9 cards and "high-grade gliomas are among the most
aggressive ..." in c05 and c11 stay; their subjects are the source's. 0 contradicted, 0 fallback.
Limit: the subject is found with a word list, not a parser; a sentence whose verb is not in the list and has no
tumor word near the start gets no subject check (the other checks still apply). In the text her model wrote, the
en dash of "fluid-fluid" is U+FFFD (a replacement character); it does not change any check.

## Phase 3 step 5: the 3D models in the app (2026-12-24)

Branch `phase3-3d`, from `phase3-rag-integration` (rebased on `main` after the RAG pull request is merged). The RAG
code is not changed in this step.

**D171. Plan and the owner's answers** (2026-12-24).
- A 3D study is T1C + T2 of the same patient (NIfTI or DICOM series). Both are checked (same patient where the files
  can show it, same space); a missing T2 is refused with a clear message, never guessed (changed by D181). 2D uploads are unchanged.
- Worker: nnU-Net (Dataset501, 2-fold ensemble) -> mask with labels 1 tumor core, 2 edema (D145), encrypted ->
  tumor core and whole tumor volumes -> side and regions from the SRI24 map (D137 to D140) -> a 96 mm cube around the
  PREDICTED tumor -> the 3D classifier. No tumor found: said so, the classifier is not run. Below 0.70: "Uncertain".
- Model files outside the repository (`SEG3D_MODEL_DIR`, `CLS3D_MODEL_DIR`), checked by SHA-256 in
  `app/inference/real3d/manifest.py` like the 2D models (D153); no fallback to the mock.
- Owner's answers:
  1. Honest numbers. nnU-Net was trained only on the "trainval" cases of prep3d `cases.csv`; the 474 "test" cases (the
     classifier's locked test set) went to imagesTs/labelsTs and were seen by neither fold. Checked in
     `ml/training/nnunet3d_kaggle.py` (test `test_the_locked_test_cases_are_not_in_the_nnunet_training_folders`): the
     split is case by case from the same `cases.csv`. The local functional check uses three fold-0 validation cases,
     labelled "fold-0 validation case" (each was trained on by fold 1, so the ensemble's number on them is not honest).
     The honest end-to-end number (nnU-Net mask -> classifier) is run later on the locked test set; the owner provides
     those cases.
  2. Pituitary data: checked on PIT_90 (its fold-0 prediction file has the input's header): 251 x 201 x 172 voxels,
     1 mm, RAS, sform only. Not the SRI24 grid (240 x 240 x 155), so pituitary scans get `cannot_verify` and no regions
     until registration exists. Skull-stripping is checked once the T1C file is in `D:\testdata\3d` (cls3d_train.py
     notes that the pituitary scans keep a band of non-brain tissue).
  3. Registration to SRI24 is postponed (a later step, listed in progress.md). Other scans get no side and no regions;
     the page says why.
  4. 3D gate: the 2D gatekeeper is tried on 5 middle T1C slices of the 3 local cases; if it refuses any real BraTS case
     it is dropped and the result says "no image gate for 3D; file and shape checks only".
  5. Smallest tumor: connected pieces under 0.1 mL are removed before measuring; a whole tumor under 0.1 mL is "no
     tumor".
  6. Training code committed: `ml/training/cls3d_train.py`, `nnunet3d_kaggle.py`, `nnunet3d_colab.py`.
  7. The facts card's `volume_ml` becomes the tumor core volume (the part CGVM measures, D140); the report must say
     "tumor core volume" so a reader does not take it for the whole lesion. Both volumes are shown on the page.
  8. An optional `gpu` dependency extra (CUDA torch) for Ayesha's laptop; the code uses the GPU when present, the CPU
     otherwise; a GPU out-of-memory error runs the scan once on the CPU, logged and shown.

**D172. New packages: nnunetv2 2.8.1 and MONAI; timm goes back to 1.0.22** (2026-12-24).
- `nnunetv2==2.8.1`, exactly the version the folds were trained with (the Kaggle script installs it), so the app runs
  nnU-Net's own preprocessing, sliding window and region handling instead of a copy. `monai>=1.5` (1.6.2) for the
  classifier's DenseNet121, as in `cls3d_train.py`. 37 packages come with them (SimpleITK, scikit-image, pandas,
  batchgenerators, dynamic-network-architectures, ...). pip-audit as in CI: no known vulnerabilities (the Pillow
  ignore of D160 unchanged).
- nnunetv2 2.8.1 needs dynamic-network-architectures 0.4.4, which requires timm below 1.0.23; the lock had 1.0.32.
  Before accepting 1.0.22 the real 2D models were run under both versions on the same 6 pictures (noise, an ellipse,
  4 axial slices of a BraTS case): the gatekeeper probability and all 4 class probabilities are bit-for-bit identical
  (largest difference 0.0). No override is used.
- timm 1.0.22 calls `torch.jit.interface`, which torch 2.15 deprecates; pytest turns every warning into an error, so
  that one message is ignored by its exact text in `pyproject.toml` (remove when nnunetv2 allows a newer timm).
  nnunetv2 ships no type information: mypy accepts its imports (`[[tool.mypy.overrides]]`), as for scipy.

**D173. Checked loading of the 3D models** (2026-12-24; `app/inference/real3d/loading.py`).
- SHA-256 first for all 7 nnU-Net files (plans, dataset, fingerprint, 2 checkpoints) and the 2 classifier files.
- nnU-Net's checkpoints do not load with plain `weights_only=True`: their training log holds numpy numbers. Exactly
  numpy's scalar and dtype types (`torch.serialization.get_unsafe_globals_in_checkpoint` lists only these two) are
  allowed for that load; no code can run, anything else is still refused. nnU-Net's own loader uses
  `weights_only=False` and imports the trainer class named in the checkpoint; the app does neither: the network is built
  from plans.json with nnU-Net's standard builder. `nnUNetTrainer_NSA250` only sets 250 epochs and a checkpoint every 10
  epochs (both training scripts), so the architecture is the standard one.
- Each checkpoint must be the final one (epoch 250), name the trainer and `3d_fullres`, carry exactly the plans and
  dataset description of the files beside it, and fit the network with every key (strict). dataset.json must say
  channels T1C then T2, the region labels, regions order [2, 1] and the reorienting reader.
- On the real files: both folds pass, mirroring allowed on all 3 axes, loading takes about 57 s on this laptop
  (hashing about 500 MB plus importing torch, nnU-Net and MONAI).
- Tests: `tests/test_real3d_loading.py` (a tiny nnU-Net plan and DenseNet121 with random weights, every refusal) and
  `tests/test_real3d_local.py` (the real files, `RUN_REAL_MODELS=1`).

**D174. Segmentation time on this laptop's CPU** (2026-12-24; `ml/evaluation/seg3d/time_inference.py`).
Intel i5-8365U (4 cores, 8 threads, low-power laptop chip), 16 GB, no GPU; 4 torch threads (as the 2D process, D152).
One case: BraTS-GLI-00000-000 from `BRATS_DIR` (240 x 240 x 155, 1 mm, T1C + T2). This case was probably in the
training data, so its Dice is a sanity check of the code path, not a result. nnU-Net's sliding window, step 0.5,
Gaussian weighting; models loaded once beforehand (57 s the first time, 3 s when the files are in the disk cache).

| Setting | Time | Whole tumor / core (mL) | Dice vs label WT / TC | Dice vs A WT / TC |
|---|---|---|---|---|
| D 1 fold, no mirroring | 94 s (1.6 min) | 56.58 / 44.22 | 0.945 / 0.979 | 0.979 / 0.994 |
| C 2 folds, no mirroring | 183 s (3.1 min); 170 s on a second run | 57.61 / 44.32 | 0.941 / 0.979 | 0.989 / 0.997 |
| B 2 folds, left-right mirroring | 355 s (5.9 min) | 57.55 / 44.32 | 0.942 / 0.979 | 0.992 / 0.997 |
| A 2 folds, mirroring on 3 axes (validation setting) | 1474 s (24.6 min) | 57.87 / 44.36 | 0.943 / 0.979 | (reference) |

Peak memory of the process: 3.6 GB (setting C, measured by the script; about 3.2 GB seen from outside during D).
Each mirrored copy costs one more full pass: time grows with folds x mirrored copies (1, 2, 4, 8). The CPU default is
the owner's choice (step 1 report); the GPU is expected to run setting A in under a minute (measured on Ayesha's laptop
later).

**D175. The result shows the top class and the runner-up** (owner's request, 2026-12-24; M-3D step 4, then 2D).
- The facts panel shows the two most likely classes with their confidence, for example "Most likely glioma (62%);
  meningioma also possible (30%)." Uncertain results (below `UNCERTAIN_THRESHOLD`) keep the amber banner
  "Uncertain — specialist review recommended", with this line directly under it; certain results show the same
  line small under the confidence bar.
- Numbers come from the stored probabilities (`analyses.model_details`, D157), not from the facts card: the card and the
  report prompt do not change (the LLM sees only the top class, as now). Percentages are rounded down, so "30%" is never
  more than the model gave, and the two shown never add to more than 100%.
- "Calibrated" only where it is true. The 2D classifier is temperature-scaled on its validation set (T 0.611, D153), so
  its line may say "calibrated confidence". The 3D classifier is plain softmax (no temperature in `cls3d_train.py` or
  `results_cls3d.json`), so its line says "model confidence" until a temperature is fitted on its validation
  predictions (an open point for the owner; it needs the validation outputs from the training run).
- Same rule for 2D later: the 2D classifier has four classes, so its runner-up may be "no tumor"; the line then reads
  "no tumor also possible (N%)".

**D176. Owner's answers to the step 1 questions; the two scripts added by the owner checked** (2026-12-24).
1. Segmentation setting: on the CPU setting B of D174 (2 folds, left-right mirroring only, about 6 min); with a GPU
   setting A (2 folds, mirroring on 3 axes, as validated). The setting used is stored with every result
   (`analyses.model_details`) and shown with it. The demo runs on Ayesha's RTX 3050 Ti (setting A).
2. Classifier: `ml/training/cls3d_train_tumoronly.py` is the script behind `cls3d_tumoronly`, run with
   `NSA_TUMOR_ONLY=5`. Its only changes against `cls3d_train.py`: the `NSA_IN` input folder, `weights_only` on the two
   loads, the results text, and one line in the data loader. The app copies its preprocessing exactly (step 3):
   T1C and mask turned to the closest RAS orientation; resampled to 1 mm (linear for the image, nearest for the mask)
   only if a voxel side differs from 1 mm by more than 0.05; brain = voxels above 0; z-score over the brain, 0 outside;
   centre = the rounded mean position of the whole-tumor voxels (labels above 0); padded by 56 voxels, a 112 cube cut
   round the centre and stored as float16; the central 96 cube taken (offset 8, no shift at test time); then
   `x * binary_dilation(m > 0, iterations=5)` on that 96 cube (scipy's default cross: everything within 5 steps along
   the axes, not a 5 mm ball); the model run on the cube and on its left-right flip (axis 2 of the batch), logits
   averaged, then softmax. Training took the mask from the ground truth; the app takes the predicted whole tumor
   (core + edema), so the cube and the kept region can differ from training where the prediction differs.
   **Not consistent:** `results_cls3d.json` in `D:\models\cls3d_tumoronly` (checksum in the manifest) does not
   contain the text ", TUMOR-ONLY input (outside tumor + 5 mm set to 0)", which this script writes into the "model"
   field whenever `NSA_TUMOR_ONLY` is above 0. So that results file was written by another version of the script, or
   by a run without the variable. The weights cannot show which. The app follows the owner's statement (masking on);
   the owner is asked for the run's log or notebook to confirm. A quick check in step 3: the classifier on the local
   BraTS case with and without the masking (one case only, not a measurement).
3. Split and pituitary preparation: `ml/training/prep3d_kaggle.py`. Checked:
   - Patients: BraTS `patient_id` is the tag and number (`GLI-00000`), so all time points of one patient share it;
     pituitary `PIT-<id>`, one per scan. `StratifiedGroupKFold(5, shuffle=True, random_state=42)` over patients, the
     first fold is the locked test set (about 20 %); the trainval patients get 5 folds the same way. Both asserts are
     there (each patient in one split; each trainval patient in one fold). nnU-Net's `splits_final.json` is made from
     the same `cases.csv`, test cases excluded (matches D171 answer 1).
   - Labels: BraTS 1 and 3 -> tumor core 1, 2 -> edema 2; pituitary tumor -> 1 (no edema label).
   - Pituitary skull-stripping: HD-BET 2.0.1 on the T1 file, then the brain mask grown by one margin for all cases;
     the T1 and T2 are multiplied by it. The margin is the smallest of 0, 2, ..., 30 mm at which at least 98 % of the
     pituitary cases keep at least 99 % of their tumor. Recorded weak points: the margin is chosen from the tumor masks
     of all pituitary cases, test cases included (one number for the whole dataset, no per-case use of a mask); the
     T2 is masked with the T1's brain mask and saved with the T1's affine without checking that the two grids agree
     (only that the shapes match, or numpy would fail); a pituitary case without T2 was trained with an all-zero T2
     channel (`has_t2`).
   - Open question for the owner: the pituitary channel 0 is the dataset's `*_T1.nii*` file. The script does not show
     whether it is contrast-enhanced; the models call the channel T1C. If those scans are plain T1, the classifier
     can tell pituitary partly by the missing contrast, which a real pituitary T1C upload would not have.
   - For the app: every training image was skull-stripped (BraTS by its own pipeline, pituitary by HD-BET). An upload
     that is not skull-stripped is outside what the models saw, and the app has no skull-stripping. Handled in
     step 3 or 5 (a check or a warning), decided with the test cases.
4. Duplicate pituitary pairs (PIT_124 = PIT_125, PIT_2 = PIT_87): different `patient_id`s, so the split can put one of
   a pair in test and the other in trainval. Checked when the owner sends `cases.csv`; the effect is recorded (at most
   2 of the 28 pituitary test cases).
5. The 2D gatekeeper on skull-stripped slices scoring just above its threshold: decided in step 5, as planned.
Also asked: the result line with top class and runner-up (D175, step 4).

**D177. 3D study upload: T1C + T2 in two requests, checked to belong together** (2026-12-24; M-3D step 2).
- Two requests, not one: the upload body is the raw file, encrypted as it arrives (D50); a form with two files would
  be spooled to a plaintext temp file. `POST /scans/studies` (the T1C) creates the scan with status `awaiting_files`
  and `study_3d`; `PUT /scans/{id}/sequences/t2` adds the T2 and queues it. The T1C comes first, so a study always
  has a known main image (`scans.upload_format` is the T1C's; each quarantine file keeps its own format,
  `stored_files.upload_format`). Only a DICOM zip or NIfTI is taken (a single DICOM file is one slice).
- A waiting study holds one of the user's two active slots (so drafts cannot pile up); the T2 needs no slot of its
  own. The T2 must arrive within 30 minutes of the T1C (`sweep.STUDY_WAIT`), else the study fails with
  `study_incomplete` and the T1C is deleted (unless the user starts it without a T2, D181). Shorter than the hour a raw upload may stay in quarantine (D50),
  because that hour counts from the T1C: a completed study still has time in the queue.
- A single upload that turns out to be a 3D volume is refused (`needs_t2`, a rejection): 3D analysis never runs on
  one sequence (D171). The worker also refuses a 3D answer from the child for a single upload. Tests that made 3D
  scans from one NIfTI file now upload studies. The upload page refuses a series or NIfTI in its 2D mode before
  sending (the worker would refuse it after a long upload).
- Checks in the sandboxed child, on both files together (`clean_study`): both 3D; where both files record them
  (DICOM), the same PatientID and StudyInstanceUID (`study_mismatch`); not the same SeriesInstanceUID or identical
  voxels (`study_same_image`); after turning both to RAS+, the same shape and affine within 0.001 mm per voxel step
  and 0.05 mm at the origin, and both or neither recording an orientation (`study_different_grid`). The identity
  fields are read, compared and dropped in the child; they are never stored, logged or sent to the parent (the tests
  look for them in every stored file). A series whose slices disagree on patient, study or frame of reference is
  refused as `multiple_series`.
- Different grids are refused, never resampled. Raw scanner series are almost never on one grid (other slice
  thickness or field of view), so today only co-registered uploads work, such as BraTS-preprocessed NIfTI. Two
  DICOM series with the same FrameOfReferenceUID could be resampled onto the T1C grid without registration (later
  step, with registration to SRI24 and skull-stripping; D171 answer 3, D176 point 3).
- `scans.study_match_checked`: true only when both files recorded patient and study and both matched; false for
  NIfTI (which records neither). The page then says "These files do not record the patient or the study, so it
  could not be checked that the T1C and the T2 belong to the same examination."
- Stored: the T1C image (sequence `t1c`, labelled by the user, unlike the single upload's assumed default, D94) and
  the T2 image (sequence `t2`), written on the T1C's affine (equal within the tolerances). A study the gatekeeper
  does not accept keeps both images, as D156. The mask stays on the same grid. Until step 3 the 3D analyzer (still
  the mock) sees the T1C only. "Export my data" adds `image_t2.nii.gz` and marks the sequence as known.
- Migration 0009: the `awaiting_files` status, `scans.study_3d`, `study_match_checked`, `progress_step` (used from
  step 3), `stored_files.upload_format`, and one quarantine file per sequence (unique index). Undoing it deletes
  unfinished studies, which the old worker cannot process.
- Upload page: a choice "2D image" / "3D study (T1C + T2)", blocked during an upload; the study has one drop zone per
  file. If the T2 fails after the T1C arrived, "Upload T2 again" sends only the T2 into the waiting study; if the
  server no longer has it (404/409), sending again starts with the T1C. Choosing another T1C deletes the waiting
  study, so it does not hold a slot for 30 minutes.

**D178. The real 3D worker** (2026-12-24; M-3D step 3; `app/inference/real3d/`, `app/worker/inference3d_*.py`).
- Where it runs: a second inference process next to the 2D one (`inference3d_server`, started by the worker on the
  first 3D study, not at start-up: it needs about 4 GB). nnU-Net and torch never run in the parsing child (D152). The
  child now returns, for a study and the real analyzer only, the clean T1C and T2 voxels (float32, RAS+, on the
  T1C's grid) with the shape and affine; the worker checks their sizes and sends them over the same length-prefixed
  protocol as 2D. The process answers with the finding, the details and the label map; the worker validates the
  reply strictly (a label other than 0, 1, 2, a tumor without voxels or voxels without a tumor fails the scan with
  `analysis_failed`). Limits: 180 s between two messages, 45 min in all, 16 GB memory.
- Segmentation (D174, D176): the 2-fold nnU-Net ensemble. On the CPU setting B (folds 0 and 1, left-right mirroring
  only, about 6 min); with a GPU setting A (mirroring on all three axes). The setting, folds, mirroring axes, device
  and time are stored with every result (`model_details.segmentation`) and shown on the page. A GPU out of memory runs
  the scan once more on the CPU with setting B; logged, stored as note `gpu_out_of_memory` and shown in words. Out of
  memory on the CPU as well: `too_large_to_process`. The probabilities are taken, not only the labels: channel 0 is the
  whole tumor (region-based training, checked on the real files).
- Cleaning: label 1 tumor core, 2 edema. Pieces (26-connected) under 0.1 mL are removed. A whole tumor under 0.1 mL
  is "no tumor": the classifier is not run, no mask is stored, and the confidence is 1 minus the highest whole-tumor
  probability anywhere.
- Volumes: tumor core and whole tumor in mL (`model_details.volumes`, both shown). The facts card's `volume_ml` is the
  tumor core (D171 answer 7).
- Side and regions: `mask_facts` with the Dataset501 scheme (the core, or the whole tumor when the core is under
  1 mL), on the SRI24 grid only. Another grid: `cannot_verify` with reason `not_atlas_grid` (the page explains that
  registration is not available yet); no orientation recorded: `orientation_missing` (the existing warning). At most 8
  regions (the facts card's limit), the most involved first; the rest are counted in `regions_left_out`.
- Classifier input, copied from `ml/training/cls3d_train_tumoronly.py` with `NSA_TUMOR_ONLY=5`: the T1C z-scored inside
  the brain, resampled as in training (float16 round trip), a 96 mm cube centred on the PREDICTED whole tumor (the
  training used the ground truth; here only the prediction exists), multiplied by `binary_dilation(mask > 0,
  iterations=5)`; the logits of the cube and of its left-right flip are averaged, then softmax (TTA). Below 0.70: uncertain. The
  probabilities are plain softmax, not calibrated (`calibrated: false`, D175; calibrated since D180).
- The report: the app writes the volume sentence itself, "The tumor core volume is X ml.", in the mock and in the LLM
  writer. A model sentence that states a volume is dropped ("volume (the app's tumor core sentence)"), so the report
  never calls the core volume something else. The prompt is unchanged, so the RAG prompt fingerprint stays
  `52d919ef151c`. CGVM measures the stored mask with the same scheme (`MaskFile.labels = "dataset501"`), so the report
  check and the facts card speak of the same part of the tumor.
- Progress on the page (`scans.progress_step`): checking the files (at claim), segmenting, classifying, measuring,
  then the report's own status. The 3D process sends a heartbeat every 30 s; each message refreshes
  `scans.updated_at`, so the stale-scan sweep (10 min) does not fail a scan that is still being segmented.
- Not yet: a 3D gatekeeper (step 5 trial; dropped, D183); registration to SRI24; the top class and runner-up line (D175, step 4).
- Owner's answers recorded (2026-12-24): the tumor-only run log (`train_log.csv`, `results_cls3d.json`) is in
  `D:\models\cls3d_tumoronly\`; it has 29 epochs, best validation balanced accuracy 0.97676, the same as the results
  file. The results file still lacks the tumor-only text, so that the run used the masking rests on the owner's word
  (supporting evidence: see the step 3 review below).
  The pituitary "_T1" files (Pandit 2025) were used as the T1C channel; they are contrast-enhanced (confirmed, see the
  step 3 review below). Some pituitary cases have no T2; nnU-Net was trained with a zero T2 channel for those
  (`nnunet3d_kaggle.py`, `prep3d_kaggle.py`). Uploads still require T1C + T2.
- Real-model check (`ml/evaluation/seg3d/run_case.py`, one BraTS case BraTS-GLI-00000-000, CPU, setting B): models load
  in 9.7 s; segmentation 576 s (slowed by a test run at the same time; D174 measured 355 s alone); whole tumor
  57.55 mL, core 44.32 mL; Dice against the label 0.942 whole tumor, 0.979 core; left; frontal lobe, insula, basal
  ganglia, ventricles; glioma 0.9949 (0.9957 without the tumor-only masking: one case, not a measurement).
- Skipped and noted: `cases.csv` and the test cases in `D:\testdata\3d\` are not there yet, so the duplicate pituitary
  check and the local check on held-out cases wait for them (step 5).
- Step 3 review (owner, 2026-12-24):
  - The pituitary T1 is contrast-enhanced. Source: the dataset paper, Pandit et al. 2025, Scientific Data, doi
    10.1038/s41597-024-04218-8: "high-resolution T1 contrast-enhanced MR scans of 136 patients". This answers the open
    question of D176 point 3: glioma, meningioma and pituitary all reach the classifier as T1C.
  - Tumor-only masking, supporting evidence besides the owner's word: in the results file of `cls3d_tumoronly` the balanced
    accuracy with the tumor blacked out is 0.667 (read from `results_cls3d.json`), against 0.785 for the whole-cube run in
    `cls3d` (the owner's figure; that file is not on this laptop). Masking removes most of the surroundings, so a lower
    figure is what one expects. It is support, not proof. 0.667 is still well above chance (0.333): with the tumor and
    3 voxels round it blacked out, a thin shell remains, whose size and shape still say something about the type.
  - BraTS-GLI-00000-000 has split "test" in `cases.csv` (checked). Neither nnU-Net nor the classifier was trained or tuned
    on it, so the Dice of 0.942 (whole tumor) and 0.979 (core) is an honest unseen result. This corrects D174, which
    called the case "probably in the training data". It is one case, not an estimate of the average.
  - Duplicate pituitary scans (`cases.csv`: 2387 cases, 474 test, of which 28 pituitary; no patient id in both splits):

    | Pair | Split | Effect |
    |---|---|---|
    | PIT_124 = PIT_125 | PIT_124 test, PIT_125 trainval fold 0: **split across test and trainval** | see below |
    | PIT_2 = PIT_87 | both trainval fold 0 | none on the test set; counted twice in the validation fold |

    nnU-Net: no effect, `nnunet3d_kaggle.py` leaves out PIT_125 and PIT_87. Classifier: `cls3d_train_tumoronly.py` trains on
    folds 1 to 4 and uses fold 0 only to choose the best epoch, so its weights never saw PIT_125; the scan had a part
    only in choosing the epoch. Without PIT_124 the pituitary recall is 27 of 27 instead of 28 of 28 (all were right), so the
    test balanced accuracy stays 0.9857. If PIT_124 were counted as wrong it would be 0.9738. The figure can be reported as
    it is, with this note. The two copies carry different tumor masks (PIT_124 9.9 mL and PIT_125 6.4 mL; PIT_2 1.0 mL and
    PIT_87 2.3 mL), so the dataset's own outlines disagree on the same image. That the images are the same comes from the
    owner's audit (correlation 0.9999998); the scans are not on this laptop.
  - `results_cls3d.json` holds its confusion matrix with the outer key as the PREDICTED class (the column sums are the 252,
    194 and 28 true cases). Read it that way when it goes to the Benchmarks page.
  - `D:\testdata\3d\` now has 6 cases: GLI_01666_000, MEN_01431_000, PIT_90 (fold 0) and GLI_00000_000, MEN_00010_000, PIT_101
    (test); splits checked in `cases.csv`. The full runs are step 5. PIT_90 has no T2 (`has_t2` false; its T2 file is
    151 kB and holds only zeros), as 36 of the 136 pituitary cases.

**D179. The 3D results page** (2026-12-24; M-3D step 4).
- Outline in two colours, tumor core cyan (as before) and edema yellow. Yellow and cyan stay apart for red-green colour-blind
  people; no status colour is cyan, and the legend names both. Each has a checkbox that is also the legend. One
  line separates the two parts (the core's). "Edema: none found" when the mask has none. Older and 2D masks, which have no
  parts, keep the single "Show tumor outline".
- T1C / T2 switch: the T2 is fetched only when chosen, once (`GET /scans/{id}/image/t2`, audited as `image_t2`). Until it has
  arrived the screen shows, and says, T1C. Slice, plane, zoom and outline stay; window and level are kept per sequence.
- Cine: Play / Pause beside the slice slider, 10 slices a second (155 slices in about 15 s), stops at the last slice; Play
  at the end starts from the first. Choosing a slice or a plane stops it. Keyboard: the button, or Space on the image.
- Classification line (D175), 3D and 2D: "Most likely glioma (62%); meningioma also possible (30%). Uncertain — specialist
  review recommended." The last sentence only below the threshold. A runner-up under 1% is not named: "every other type is
  below 1%". A 3D scan without a tumor has no line (the classifier did not run).
- **The 3D confidence is not calibrated.** The owner asked for calibrated confidence; the 3D classifier has no temperature
  (D175), so its numbers are plain softmax (changed by D180: calibrated since). The page says "Model confidence" and never "calibrated"; the stored result
  and the export say `calibrated: false`. To calibrate it, the validation outputs (logits) of the training run are needed. The 2D numbers are calibrated.
- Owner's rule: no model names, CPU/GPU setting or technical notes on the clinical page. Removed there: the models line, the
  segmentation setting, the GPU-out-of-memory note (this replaces "shown with it" in D176 and "shown in words" in D178),
  the mock's name in the "Test model" notice (the notice itself stays: it is a safety warning), and the grid sizes in the
  "not aligned to the brain atlas" reason. They are kept in `analyses.model_details`, in the audit log entry
  `scan.finished` (analyzer, models, setting, device, note) and in full in the export (`technical_details` in result.json).
  The brain MRI score on a refused scan stays: it is the owner's earlier decision (D156).
- Found and fixed: the text that a study's files do not record the patient (D177 says the page shows it) was in the API but
  not on the page.
- Progress text while a scan runs only, also read out by screen readers. A study is called slow after 20 minutes instead
  of 2, because several minutes are normal.

**D180. The 3D classifier is calibrated** (2026-12-24; M-3D step 5; replaces "not calibrated" in D175, D178, D179).
- Probabilities = softmax(mean logits / T) with T = 0.7584; mean logits = the average of the cube's and its left-right flip's
  logits, the same flip averaging as before. T below 1 makes the model more confident: it was slightly underconfident.
- The owner fitted T on the 370 validation scans (fold 0) and checked it once on the 474 locked test scans:

  | | ECE | Accuracy | Share below 0.70 |
  |---|---|---|---|
  | Validation, before / after | 0.0205 / 0.0096 | unchanged | 0.049 / 0.035 |
  | Locked test, before / after | 0.0275 / 0.0119 | 0.981 / 0.981 | 0.032 / 0.015 |

  A temperature never changes which type comes first, only how sure the number is.
- **Limit: T was fitted on cubes cut with the expert's outline; the app cuts them with nnU-Net's outline.** Where
  that outline is off, the input differs from what T was fitted on, so in the app the calibration is an approximation.
  Its error with nnU-Net's outlines has not been measured; that needs the end-to-end run on the locked test set
  (D171 answer 1). Fold 0 also chose the classifier's epoch, so the validation figures are a little optimistic.
- `calibration_cls3d.json` is in the manifest with its SHA-256 (`33ac2c87...`) and the expected temperature; a missing,
  changed or different file makes the 3D models unavailable. There is no fallback to uncalibrated numbers.
- Stored with each result: `calibrated: true` and `temperature`. The page keeps the words "Model confidence" for 2D and 3D.
  Results from before keep `calibrated: false`.

**D181. A 3D study with an empty or missing T2 is analysed, with a warning** (owner's decision, 2026-12-24; changes D171 and
D177, which refused a missing T2).
- The page says "T2 is empty or missing; the outline may be less accurate." above the result, in the warning style.
- Empty: a T2 file whose voxels all have one value. Missing: the user ticks "This examination has no T2" on the upload page
  (`POST /scans/{id}/sequences/t2/missing`). Never by itself: a T2 that was lost on the way still ends in
  `study_incomplete` after 30 minutes, because the app cannot tell "there is none" from "it did not arrive".
- In both cases the models get a T2 of zeros, as nnU-Net was trained on the pituitary cases without a T2 (36 of 136).
  **It never saw a glioma or meningioma without a T2.** Edema is seen mainly on T2, so expect the edema part, and with it the
  whole-tumor volume, to suffer (tried on two cases in D182; on one the outline was mostly wrong). The classifier uses the T1C only, but its cube
  is cut with that outline.
- `scans.study_t2` (present, empty, missing; migration 0010). Audit log: `scan.study_without_t2`, and `t2` in
  `scan.finished`. The export's result.json has the same warning. A study without a T2 has no "same examination"
  warning, since there is nothing to match, and no T1C / T2 switch in the viewer.
- Also in the report and its PDF, and no side, no regions and "Uncertain" with it: since D184.
- Zip-bomb guard, found with PIT_90: its all-zero T2 packs 229:1 and was refused as unsafe (limit 100:1). A `.nii.gz`
  may now pass that ratio while it unpacks to at most 128 MB, which a 1.3 MB file could reach before as well. Above that
  the ratio applies as before; the 1 GB limit and the limits for zips are unchanged.

**D182. Functional check, not an evaluation: the six local real cases through the app's 3D analysis** (2026-12-24; M-3D step 5; `ml/evaluation/seg3d/run_cases.py`, numbers in
`results/six_cases.json`). Cleaned as the parsing child does, analysed as the inference process does, CPU, setting B, one case at a time.

| Case | Set | Dice whole / core | Core volume, app / expert | Class, nnU-Net outline | Class, expert outline | Time |
|---|---|---|---|---|---|---|
| GLI_01666_000 | fold-0 validation | 0.920 / 0.758 | 52.67 / 60.13 | glioma 0.990 | glioma 0.993 | 3.3 min |
| MEN_01431_000 | fold-0 validation | 0.781 / 0.889 | 1.77 / 2.14 | **glioma 0.793, wrong** | **glioma 0.906, wrong** | 8.7 min |
| PIT_90 (empty T2) | fold-0 validation | 0.891 / 0.889 | 3.66 / 3.77 | pituitary >0.999 | pituitary >0.999 | 10.1 min |
| GLI_00000_000 | locked test | 0.942 / 0.979 | 44.32 / 44.47 | glioma 0.999 | glioma 0.998 | 6.9 min |
| MEN_00010_000 | locked test | 0.954 / 0.954 | 4.91 / 5.03 | meningioma >0.999 | meningioma >0.999 | 9.0 min |
| PIT_101 | locked test | **0.335 / 0.323** | 1.28 / 1.27 | pituitary >0.999 | pituitary >0.999 | 14.2 min |

- **What this is:** a check that the app runs the real models as intended, on six cases only. It says nothing about how often the
  models are right. The evaluation comes later: a larger run on the locked test set, on a GPU, is planned (end to end, with nnU-Net's
  outlines, as D171 answer 1 asks). Do not quote these numbers as results.
- Known weak spots, both explained below: **PIT_101** (outline mostly in the wrong place) and **MEN_01431_000** (confident wrong type).
- Class = the type with its calibrated confidence (D180). Volumes in mL. Time = cleaning and analysis, without loading the models.
- Type right in 5 of 6: validation 2 of 3, locked test 3 of 3.
- The fold-0 numbers are optimistic: nnU-Net's fold 1 trained on those cases, and the classifier's epoch and temperature were chosen on
  fold 0. The test cases were seen by no model. Six cases show that the app runs the models; they do not measure how good they are.
- **MEN_01431_000 is called a glioma with 0.793, above 0.70, so the page does not mark it uncertain.** nnU-Net's outline is not the cause: with
  the expert's outline the classifier says glioma too (0.906). A small tumor (2.1 mL core) with much edema (8.3 mL) near the midline.
- **PIT_101: the volume is right and the outline is mostly in the wrong place.** A small tumor (1.3 mL) beside the normal gland; the expert's
  outline was looked at on the scan and lies where it should, so it is the model's error, not a shifted file. A correct volume
  does not mean a correct outline. The type does not suffer.
- **Pituitary scans look different from all others.** They show skin, skull and eyes (4.0 and 4.4 L that is not zero, against 1.4 to 1.5 L in the
  four BraTS scans), because their brain mask was grown by a wide margin to keep the tumor (D176 point 3). The models can partly
  recognise a pituitary case by its preparation, so the pituitary figures (28 of 28 on the test set) are probably too good for a
  scan prepared like BraTS. The tumor-only cube hides most of it, but the z-score still uses the whole head. Not measured here.
- Side and regions: the correct side (left) for three BraTS cases; MEN_01431_000 lies across the midline without enough on each side for "bilateral", so
  "cannot verify"; the pituitary scans are not on the atlas grid (D171).
- Time: 3 to 14 minutes, more than the "about 6" of D174, because of the bigger pituitary scans and a laptop that slows down when hot.
- What a missing T2 costs (D181): two cases with their real T2 replaced by zeros (`results/zero_t2.json`):

  | Case | Dice whole / core | Whole-tumor mL (expert) | Type | Side |
  |---|---|---|---|---|
  | GLI_00000_000 | 0.942 / 0.979 -> 0.839 / 0.943 | 57.6 -> 50.4 (57.3) | glioma 0.999 -> 0.977 | left, unchanged |
  | MEN_01431_000 | 0.781 / 0.889 -> **0.164 / 0.428** | 7.9 -> 3.3 (10.4) | glioma 0.793 -> meningioma 0.643 (uncertain) | cannot verify -> midline, with "brainstem" |

  The glioma stays usable. On the small meningioma the outline is mostly wrong, and side and regions follow the wrong outline. The right type there
  is luck: the classifier saw a cube cut with a wrong outline. This is why the app gives no side or regions without a T2 and marks
  the type uncertain (D184); the table shows what the models measured, before that rule.

**D183. No image gate for 3D** (2026-12-24; the trial of D171 answer 4).
- Tried: five middle axial T1C slices of each of the six local cases (40 to 60 % of the brain's height, fixed before the run),
  made into pictures as for a single DICOM slice, scored by the 2D gatekeeper with its own threshold (0.99755). A case
  passes with at least 3 of 5 slices. `ml/evaluation/seg3d/gate_trial.py`, `results/gate_trial.csv`.

  | Case | Slices accepted | Lowest score |
  |---|---|---|
  | GLI_01666_000 | **2 of 5: refused** | 0.98943 |
  | GLI_00000_000 | 4 of 5 | 0.99565 |
  | MEN_01431_000, MEN_00010_000, PIT_90, PIT_101 | 5 of 5 each | 0.99803 |

- A real BraTS glioma is refused, so by the rule agreed beforehand the gate is dropped. The slices score high (0.989
  and more) but the threshold is very strict. Lowering it to fit these six cases would be tuning on them.
- Consequence: **the app does not check that a 3D upload shows a brain.** `is_brain_mri` is true for every 3D result without
  having been tested. The result stores "No image gate for 3D; file and shape checks only." (`image_check`, in the export; not on
  the results page, D179), and the upload page says "The app cannot check that a 3D file shows a brain. Upload brain MRI only."

**D184. Without a T2: no side, no regions, and always "Uncertain"** (owner's decision, 2026-12-24, after D182; adds to D181).
- For a 3D study with an empty or missing T2, `hemisphere` is `cannot_verify` and `regions` is `[]`, with the reason "Side and regions cannot
  be verified for this scan, because its T2 is empty or missing." The type is marked uncertain whatever its confidence; the
  confidence itself is not changed. The volumes and the outline stay, with the warning of D181.
- Why: without its T2, MEN_01431_000 got an outline mostly in the wrong place (Dice 0.164), and with it a wrong side and "brainstem".
- "No tumor" without a T2 is uncertain too: a model that misplaces a tumor can also miss one. The owner spoke of the
  classification; this goes one step further, on the safe side.
- Applied in `build_facts_card`, so the page, the history, the report, the checks and the export follow the same card. The stored
  `location` reason is `no_t2`; what the models measured there is not kept.
- The report and its PDF show the T2 warning at the top (`t2_warning`), and the reason why no side is named (`location_warning`).
- The volume sentence in the report is still compared with the outline and can read "Location verified": that means it matches the
  outline, not that the outline is right (the note under every report says so).
- Found on the way: the frozen prompt (D169) tells the language model "This is a single 2D image" for every card without a location, also
  a 3D one. The prompt stays as it is; the writer now drops a sentence that calls a 3D scan a 2D image or a single image.
- The "Uncertain" banner on the page then says "Without a usable T2, this result cannot stand on its own.", not that the model is not
  confident enough: its confidence may be high.
- Results from before this decision keep their old card.

**D185. The real 2D pipeline: detect, then locate, then name** (M-2D, 2026-12-25; owner's design, replaces the 2D part of D152, D155).
- In simple words: first "is there a tumor?", then "where?", then "which type?", and the type is read from the tumor alone.
  gate2 and the skull check (D188) -> cls4, tumor or no tumor only -> seg2d draws the outline -> the crop classifier names the
  type -> cls4 and the outline are compared (D187).
- Why: with the tumor blacked out, cls4 still named pituitary 100% and glioma 93% of the time: it reads the picture around the
  tumor. The crop classifier sees only the outlined tumor and a thin rim; everything else is black.
- cls4 says "tumor" when 1 - p(no tumor) >= 0.5. Its guess of the type goes to the audit log and the export only.
- Outline: U-Net with a ResNet34 encoder, 256 x 256, mean of the image and its mirror image, tumor above 0.5. The page shows **every
  outlined piece**; the crop is cut with **the largest piece only**, as in training.
- Crop: `crop()` of `ml/training/cls2d_crop.py` without its random changes; a test compares them pixel for pixel.
- Type: 5 folds, image and mirror image; probabilities = mean over the models of softmax(mean logits / T), **T = 0.8287**. Below
  0.70 the result is "Uncertain". The runner-up is named as for 3D.
- Calibration (`ml/training/cls2d_calibrate.py`): one T, fitted on out-of-fold validation predictions. Expected calibration error 0.021
  -> 0.005 on validation and 0.030 -> 0.014 on the Cheng test images. The accuracy does not change. Measured on crops cut with the
  **expert's** outline; in the app the crop is cut with seg2d's outline, so the confidence there is not measured. A check on BRISC exists
  too and is not listed here (owner's decision); improvement is claimed only for the two sets above.
- Files: outside the repository (`SEG2D_MODEL_PATH`, `CLS2D_CROP_MODEL_DIR`), SHA-256 in `real2d/manifest.py`, loaded as in D153. 2D
  analysis needs all four models; there is no fallback. New package: `segmentation-models-pytorch==0.6.0` (owner's approval).
- The analyzer is `gate2-cls4-seg2d-crop-v1`. Results of `gate2-cls4-v1` keep their card; the page says they are from before outlines.
- The outline is stored encrypted like a 3D mask, on the stored image's own axes.
- Time on this laptop's CPU: the models load in about 40 s; an image takes about 5 s, 3 s when nothing is outlined, 11 s at the
  largest size allowed (8192 x 8192).

**D186. A tumor that is suspected but could not be outlined: "cannot_determine"** (owner's decision, 2026-12-25).
- cls4 says tumor and there is no outline: `tumor_present` true, label `cannot_determine`, confidence null, always uncertain, no mask.
  There is no crop to read the type from, and cls4's guess is not trusted (D185). 2D only; the contract refuses it elsewhere.
- Its report is fixed sentences, the same from every writer. The language model is not asked, so it cannot invent a type.
- The outlined area (percent of the image, all pieces) is stored beside the facts card, like the 3D volumes, and shown on the
  page. The report writer never sees it.

**D187. The cross-check and the smallest outline that counts** (owner's decision, 2026-12-25).

  | cls4 | Outline | Result |
  |---|---|---|
  | tumor | yes | the type |
  | tumor | no | `cannot_determine`, uncertain (D186) |
  | no tumor | yes | the type, always uncertain: "The two checks disagree" |
  | no tumor | no | no tumor, with cls4's confidence |

- An outline counts when its largest piece covers at least **0.1% of the image**. Chosen on 8 images: the smallest outline of a real tumor
  was 0.267%. It removes specks; it is not a measured limit.
- **Correction to the trial.** The trial gave 0.066% for the false outline on `no_tumor_1.jpg`, and the limit was meant to remove it. The
  trial read the file without its EXIF note, which says the picture must be turned by 180 degrees. The app turns it (the head is then upright),
  and the false outline is **1.256%**, larger than the smallest real tumor, so no minimum area can remove it. The limit stays at
  0.1%, and the cross-check is what catches this case.
- What remains: that healthy image still gets an outline and the type "pituitary" (0.986). Since D191 the headline says that the checks
  disagree, not "Pituitary tumor", 98%. High
  confidence here only means "if this area is a tumor, it looks like a pituitary one".

**D188. Skull-stripped 2D images are refused** (owner's decision, 2026-12-25). *The rule and its limits below are replaced by D238.*
- The 2D models learned from images with the skull. A slice without it gets no result, the reason in words and the image to look at.
- `real2d/skull_check.py`; all three must hold: at least 95% of the background is black; the edge of the head is less than 1.4 times as
  bright as the brain (no bright scalp); less than 25% of the band under the edge is dark (no skull ring).
- Tried on: 28 of 28 skull-stripped slices caught (4 of them JPEG copies), 0 of 22 pictures with a skull. **The limits were chosen on these same
  pictures**, so this shows that the check works, not how often. The margins are small: 1.351 on the stripped side and 1.503 on the
  other, with the limit at 1.4. Known misses: tightly cropped images and grey backgrounds.
- With the gatekeeper: a score of at least 0.5 and a skull-stripped look gives this message, also below the gatekeeper's strict threshold;
  "we could not confirm a brain MRI" would send the user looking for the wrong problem. Either way there is no result.
- Error code `skull_stripped`, status `rejected`, no facts card. The scores are in the audit log.

**D189. The real 2D models in the app: a functional check** (2026-12-25). `ml/evaluation/seg2d/run_cases.py`, `results/cases.csv`.

  | File | True class | cls4: tumor | Outline, % of image | Type, confidence | Uncertain? | Skull check |
  |---|---|---|---|---|---|---|
  | glioma_1.jpg | glioma | 0.9997 | 0.830 | glioma 0.989 | no | passed |
  | glioma_2.jpg | glioma | 0.9997 | 2.069 (largest piece 0.981) | glioma 0.987 | no | passed |
  | meningioma_1.jpg | meningioma | 0.9998 | 4.491 | meningioma 0.988 | no | passed |
  | meningioma_2.jpg | meningioma | 0.9999 | 1.836 | meningioma 0.987 | no | passed |
  | pituitary_1.jpg | pituitary | 0.9997 | 0.839 | pituitary 0.989 | no | passed |
  | pituitary_2.jpg | pituitary | 0.9999 | 0.267 | pituitary 0.988 | no | passed |
  | no_tumor_1.jpg | no tumor | 0.0114 | **1.256, false** | **pituitary 0.986, wrong** | **yes: the checks disagree** | passed |
  | no_tumor_2.jpg | no tumor | 0.0115 | 0 | no tumor 0.989 | no | passed |
  | GLI_00000_000, slice | glioma | not run | not run | refused | | skull-stripped |
  | GLI_01666_000, slice | glioma | not run | not run | refused | | skull-stripped |
  | MEN_00010_000, slice | meningioma | not run | not run | refused | | skull-stripped |

- **What this is:** a check that the app runs the models as intended, on 11 pictures. It says nothing about how often they are right. Do
  not quote it as a result.
- The images are from BRISC's test split. The slices are from the 3D check's BraTS cases; the PIT ones still show skin and skull (D182).
- Three of them also went through the whole worker (upload, parsing child, inference process, encrypted outline), with the same answers.

**D190. No model names or scores on clinical pages, a banner, and local time** (owner's decision, 2026-12-25; extends D179, changes D156).
- The page of a refused scan no longer shows the gatekeeper's score and threshold; the dashboard, the history and the "test model" notes no longer
  name a model. Names and scores are in the audit log and the export. A refused skull-stripped image has scores in the audit log only.
- "Test version — report checking is simulated" is on every result page, report page and PDF page while the mock checker runs. It goes away by itself
  when a real checker is the default (`checker_is_mock`); a report keeps the banner of the checker that checked it.
- The pages already used the computer's time zone. The report and the PDF now do too: the browser sends its zone (`?tz=`). A missing or unknown
  zone gives UTC. The text always names the offset, because a PDF is read elsewhere. The data export keeps UTC.

**D191. When the two checks disagree, that is the headline** (owner's decision, 2026-12-25; changes how D187 is shown).
- cls4 says no tumor but an area is outlined: the headline is "Checks disagree: possible abnormal area. Specialist review required.", with
  "Outline resembles: pituitary" small below it. No type as the headline, no confidence, no runner-up. The outline stays visible.
- The same words are on the result page, the report and the PDF. The history and the dashboard say "Checks disagree: possible abnormal area"
  with an empty confidence. The label "Uncertain — specialist review recommended" and the reason stay.
- The facts card does not change, so the confidence is in the data export (`result.json`) and in the audit log (`type`). It is also in the
  answer of `GET /scans/{id}`, which the export shares; the page does not show it.
- The report is fixed sentences, and the report writer is not asked: a language model can then not state a type or a percentage. The facts
  card cannot say that the checks disagree, so the worker reads it from the stored details (`presence`).
- The history filter still finds such a scan under the type its outline resembles.
- A report written before this change keeps its old sentences; it only gets the new headline.
- The viewer writes its zoom as "1×", "1.25×" instead of "100%", "125%". The CI failure on 31ffaf3 was this text: a test that
  allows no "0%" on the page ran after the image had appeared. It depended on speed, not on the language or time zone.

**D192. A 2D image is one PNG or JPEG; DICOM is for 3D studies only** (owner's decision, 2026-12-25; ends the single DICOM slice of D70, D154).
- Reason: a single DICOM slice was never tested with the real 2D models. None was in the training or test data (D154).
- `POST /scans` takes PNG and JPEG only, judged by the first bytes. DICOM: "For 2D, upload a PNG or JPEG. DICOM scans go under 3D
  study." NIfTI gets the same sentence with its own name. Before, a zip or NIfTI file was stored first and refused by the worker, and
  one that held a single slice was analysed as 2D; that way in is closed too.
- The page: 2D has "Drag one image here" and "Choose file" (one file, no folder, no folder drop). A 3D study keeps files, folders and
  folder drop. Each mode names only its own size limit: 20 MB, or 500 MB for each file.
- A single DICOM file has no place now: a 3D study needs a whole series, and says so.
- Kept: the worker can still read a single slice (`real2d/slices.py`), but no upload reaches it. Results made before stay readable.

**D193. The upload page states requirements, not limitations; the T2 is required there** (owner's decision, 2026-12-25; changes how D181 and
D183 are shown, and the texts of D171, D177 and D192).
- The checkbox "This examination has no T2" is gone. "Upload study" stays disabled until a T1C and a T2 are chosen.
- The API is unchanged: `POST /scans/{id}/sequences/t2/missing` still works, and a study with an empty or missing T2 still gets the warning, no
  side, no regions and "Uncertain" (D181, D184). Someone who really has no T2 can no longer start a study from the page.
- Limitations the page no longer states. They still hold, and belong in the thesis:
  - The app cannot check that a 3D file shows a brain. There is no image gate for 3D (D183).
  - The patient and examination are compared only when both files record them. NIfTI files do not, so two NIfTI files of different patients on the
    same grid are not noticed. The result says when it was not checked.
  - Both files must be on one voxel grid. Files on different grids are refused, never resampled (D177).
  - Names or dates drawn into a 2D picture stay in it. Only the details stored beside the picture are removed.
  - A 2D image must be PNG or JPEG because single DICOM slices were never tested (D192).

**D194. The files of a case folder are found by name** (owner's decision, 2026-12-25; the number rule and the limits below were added while building).
- Names only choose the box a file goes in, in the browser. The page shows the choice before anything is sent. What a file is, is still judged by
  its content, in the browser and on the server. File names are not sent.
- T1C: `t1c`, `t1ce`, `t1gd`, `t1_contrast`. T2: `t2`, `t2w`. The name must stand on its own, in any case. Never: `t2f`, `flair`, `t2star`, or a name
  with `seg`, `mask` or `label`. A name that says both is neither.
- **Numbers.** The files in `D:\testdata\3d\` have no sequence in their names: they are `<case>_0000` and `<case>_0001`, and `<case>` is the outline.
  Those are the T1C and the T2 of our training set (`channel_names` in `ml/training/nnunet3d_kaggle.py`). This counts only when no name in the
  folder says T1C or T2, and only for a pair without `_0002`: other nnU-Net sets number four sequences in another order.
- **A plain `T1` is not guessed.** The original pituitary files are `101_T1` and `101_T2`. A T1 may be without contrast, so the T2 is filled and the
  page asks for the T1C.
- "Choose case folder", or a folder dropped beside the boxes, replaces both boxes, so no file of an earlier case stays. A missing file is named:
  "This folder has no T2 file. Choose the T2 file yourself." A folder that holds several cases is refused: its files could be of several patients.
- A folder in one box: the DICOM files of one series, or the NIfTI file whose name fits. When none or several fit, a list of the folder's scans to
  pick from. Hidden files, tables, notes and pictures are ignored.
- DICOM files have no telling names. When their folders do (`T1C/`, `T2/`), those are used.

**D195. The model processes get a placeholder user name** (2026-12-25; fixes D178 on Windows).
- The worker starts them with a small environment without secrets. MONAI asks for the user name when it is imported, and Windows takes it from
  `USERNAME`. Without it the 3D process ended while starting, so every 3D study failed with "The analysis model is not available on this
  server". The six cases of D182 did not show it: they ran outside the worker.
- `USERNAME` is now always `inference`, never the real name. A test starts the real 3D process with this environment.
- The live scripts (`e2e/live-*.spec.ts`) run against the real models since 2026-12-25. They check the way through the app, not the tumor type of
  a drawn head. Which side the outline is on is checked in `e2e/app`.
**D196. The report model leaves memory before a 3D study** (2026-12-25; changes D168).
- Measured on this laptop (16 GB): a full-size study needs up to 4.3 GB in the 3D process, and `llama3.1:8b` holds 5.4 GB. With both, a real case
  (GLI_00000_000) failed with `analysis_failed`: Windows had no memory left to give out. Small drawn studies did pass.
- Before each 3D study the worker asks Ollama to unload the report model (`keep_alive` 0). The next report loads it again, which takes about
  half a minute. If Ollama does not answer, the study goes on.
- The worker does one job at a time, so a report and a study never need the memory together.

## Phase 3: the real report checker switched on (2026-12-25)

**D197. `cgvm-1` checks every new report, with the setting that was evaluated** (owner's go, 2026-12-25; ends the mock of D143).
- `DEFAULT_CHECKER` is `cgvm-1`. The worker gives it the stored outline, decrypted in memory only, with its labels (D178).
- `THRESHOLDS` is now the chosen setting of D148: volume within 10% or 1.0 mL (was 2.0), a region not involved from 3 mm (was 5). The published
  result (863 of 893 mistakes caught, 2 of 639 correct sentences flagged, D149) belongs to this setting. A test compares it with
  `chosen_setting.json`. The class `Thresholds` keeps the starting values, and the evaluation script uses those as its "defaults", so its
  tables can be made again.
- The facts card is not affected: neither value decides its side, its regions or its volume.
- Reports checked by the mock before this keep their result and are not checked again (D203).

**D198. A volume is compared with the tumor core, however small** (owner's decision; changes D140 for volume claims only).
- The facts card and the report state the core volume (D178). With a core under 1 mL the checker measured the whole tumor instead, so a correct
  "0.8 ml" was contradicted by 12.5 mL. Now a volume claim is held to the core; side, region, size and midline keep the 1 mL fallback. A
  mask without any core voxel is held to the whole tumor.
- This differs from "exactly as evaluated", for a case the evaluation did not contain: its smallest core was 1.39 mL.

**D199. What is still checked when the place cannot be** (changes D144 rule 6).
- Outline not on the SRI24 grid: volume and size are measured on its own grid; side, region and midline crossing cannot be verified. Tilted axes: no
  axial diameter either, so a size can only be contradicted (as D144 rule 5).
- No usable T2 (D184): side, region and midline crossing cannot be verified, even if an older facts card names a side; volume and size are checked.
  They match the outline, which may itself be wrong.
- A 2D image: "A single 2D image has no known orientation."; a volume or size: "cannot be measured on a single 2D image". The 2D outline is never opened.
- An unreadable, empty or missing outline: every claim cannot be verified, and the report is still finished.

**D200. The language model's raw draft is stored and checked too** (owner's decision, 2026-12-25; for the thesis and the later Report trail page).
- In the encrypted report file (`StoredReport.raw_draft`, optional, so older reports still open): the reply as text, and every sentence as the
  model wrote it with its section, whether it was kept, reworded or removed, the reason, its final words, and the result of `cgvm-1`.
  Final report and draft are checked in one go, so the outline is measured once. No database change.
- Background sentences are stored but not checked: they are general knowledge. A sentence over 500 characters, or with an impossible number, has no
  check. A broken draft never costs the report.
- A report written with fixed sentences after an unusable reply keeps that reply; all its sentences count as removed. No draft exists when the
  model gave no answer, or was not asked (D186, D191).
- Not in the logs and not in the answer for the page. In "Export my data" as `report_draft.json`, with a note that it is not a report.

**D201. The label says what was compared** (owner's decision, 2026-12-25; changes the words of D115, not the colours or their meaning).
- Side or region: "Location verified" / "Location contradicted". Volume: "Matches the measured volume" / "Does not match the measured volume
  (measured X mL)". Size: the same with mm (the largest diameter). Midline: "Matches the outline" / "Contradicted by the outline". "Cannot
  verify" for every kind.
- With several claims the worst status decides (D115), and the label comes from the claims that have it; different kinds are joined.
- The words are made in one place, `app/reports/wording.py`, and sent as `shown`, so the page and the PDF cannot differ.

**D202. Uncertainty is shown, not hidden** (owner's decision, 2026-12-25; changes D117 and D132 for the display).
- On the page and in the PDF, contradicted sentences are highlighted in red and those that cannot be verified in grey, each with a short plain
  reason, such as "The outline is mostly in the left hemisphere (97%)." or "A single 2D image has no known orientation."
- Verified sentences stay plain, with a small green mark and their label: no evidence line and no claim list.
- The list of claims is shown only under a highlighted sentence with several claims, where it says which one is meant.
- All evidence stays in the stored report and in the export.
- On a finished report red and grey are rare: the writer already removes places and volumes that do not match the facts card, which comes from the
  same outline. The check of the raw draft (D200) is where most of them are.

**D203. Older reports keep the result of the earlier test checker** (owner's decision, 2026-12-25).
- They are not checked again. The report and its PDF say "Checked by the earlier test checker." and keep the banner "Test version — report
  checking is simulated". Its own text is the reason for a highlighted sentence. New reports and all result pages have no banner.

**D204. Evaluation of the raw drafts: what the model wrote, and who caught its mistakes** (owner's decision, 2026-12-25).
- `ml/evaluation/cgvm/eval_raw_drafts.py`, guide `docs/eval_raw_drafts.md`. Cases go through the app's own report path. N = claims of the raw draft that
  `cgvm-1` contradicts, A = those in sentences the writer removed, B = contradicted claims in the final report; also by kind: side, region,
  volume, size, midline.
- `--masks predicted`: outline from the real 3D models, default the six local cases. `--masks ground-truth` (the owner's addition, because six are too
  few): outline from the expert, default the 100 cases of the CGVM test split and the 28 pituitary test cases. The full run is for the GPU laptop.
- The case numbers of D149 depend on the whole list of 1251. The script refuses any other count, and compares the core volume of each of the
  100 cases with the published test file, so the split is proven to be the same one. `--trial` takes any cases and labels the output "not a result".
- Expert cards say 95% for every case, because an expert gives no confidence. The expert labels 1 and 3 become the core, 2 the edema.
- Pituitary scans are off the atlas grid, so side, region and midline are all "cannot verify" there. Only volume and size can be judged. An invented
  side is counted under "cannot verify", not under N.
- Committed: numbers only. The drafts and outlines stay in `ml/evaluation/cgvm/raw_drafts/` (git-ignored), since they may echo paper text.
- Its time limit for one answer is 30 minutes, not the app's 10: the text is measured here, not the speed.
- **Proof on this laptop, 2 cases per mode, not a result:** 4 of 4 reports written by the model, 13 claims in the drafts, 0 contradicted, 0 in the final
  reports; about 5 to 6 minutes a report on the CPU. The outlines gave the same core volumes as D182 (52.7 and 3.7 mL).
- What this suggests, to be tested by the full run: the model mostly copies the card, so N may be small, and then the thesis number says that the
  card works rather than that the checker is needed. The checker's own strength is measured with injected mistakes (D149).
- Seen in both pituitary drafts: "The location cannot be determined from a single image", although the scans are 3D. The writer replaced it. It names no
  place, so it is not a claim and is counted nowhere except as a removed sentence.

## Phase 3: realistic report layout, patient details kept apart from the AI (2026-12-25)

**D205. The report has the sections of a radiology report** (owner's decision, 2026-12-25; changes D165, D190 and D191 for the display only).
- Header, notices, Examination, Technique, Clinical indication, Findings, Impression, Limitations, Disclaimer. Built once, in `app/reports/layout.py`, and sent as
  `document`, so the page and the PDF cannot differ.
- Everything outside Findings and Impression is written by the app from the upload. It is not checked and has no status.
- Comparison, background and sources are not shown. Background and sources stay in the stored report, in the API's `report` and in the export; the Report
  trail page (Block C) will show them. The fallback notice no longer mentions background for the same reason.
- A sequence is named only for a 3D study, where the user labelled the files. For a 2D image and for older single 3D files it is "not recorded", never guessed.
- The grey notice about a missing location moved from the top to Limitations. The amber T2 warning is in both places: it changes how the result is read.
- Nothing about writing a report changed: same prompt (`52d919ef151c`), same facts card, same stored file. Older reports open in the new layout.

**D206. The impression always ends with "Specialist review recommended."** (owner's decision, 2026-12-25).
- The app's own older closing sentences ("Review by a qualified specialist is required." and two like it) are left out of what is shown, because they say the
  same. The stored report keeps them. The disclaimer still says that review is required, on every page of the PDF.
- The line has no status: it is not a claim. The headline "Checks disagree: ... Specialist review required." keeps its words (D191).

**D207. Patient details have their own encrypted table, and no AI step gets them** (owner's decision, 2026-12-25).
- Seven optional fields: name, patient ID, age, sex, referring doctor, clinical indication, exam date. No defaults. A date of birth is never stored.
- Table `patient_details` (migration 0011), one row per scan. All fields are one AES-256-GCM value with its own random data key, wrapped by a key derived
  from the master key; both are bound to the scan id, so a value copied to another row does not open. A new data key at every save.
- They are sent on their own after the scan was accepted, and are put into the report only when it is shown or downloaded. So the facts card, the
  prompt (`52d919ef151c`), the raw draft and the stored report file cannot hold them, and a correction needs no new report.
- The worker, where every AI step runs, has no key object for them and never asks for the table. `tests/test_patient_privacy.py` proves it for a 2D and
  a 3D scan: image models, language model request, checker, stored files, SQL statements, logs and audit log.
- Only the owner of the scan sees them, admins included. A refused form names the field and never repeats what was typed.
- Damaged details do not block the report: those fields say "Could not be read". Saving them again repairs it.
- The master key rotation script (D53, later) must also wrap the keys of this table again.

**D208. History shows the patient ID, the Dashboard nothing** (owner's decision, 2026-12-25; replaced for the Dashboard by D231).
- No name in any list. The Dashboard is the page most often open on a shared screen.
- One "viewed" audit entry per loaded page of History that shows at least one ID, with the number of scans, not one entry per scan.

**D209. Patient details in the audit log, the export and deletion** (2026-12-25).
- Added, viewed, changed and deleted are audited with the scan id, the names of the fields and where they were shown; never a value.
  Saving without a change writes nothing.
- "Export my data" has them as `patient_details.json` with a note that they identify a person, and in the report's header.
- Deleting them, the scan or the account removes the row with its key. The first two are audited as `patient.details_deleted`; so is each scan of a deleted account.

**D210. Exam date, and letters the PDF can print** (owner's decision, 2026-12-25).
- The exam date is a field of its own. Without it the report says "Not recorded"; the upload date never stands in for it.
- The form takes only letters the PDF font has: Latin with accents, Greek, Cyrillic. Otherwise the PDF would print codes in place of a name.
  Urdu and Arabic need another font and right-to-left text: a later improvement.

## Phase 3: Report trail, review and approval (2026-12-25)

**D211. The Report trail: how a report was made, in six steps** (owner's decision, 2026-12-25).
- For the owner of the scan with the clinician role, as a second tab. Not in the PDF. Built from what is stored, no model runs again.
- New reports store title, year, page and an excerpt of at most 200 characters of every passage the writer was given; never a whole passage (copyright and
  size). The excerpt of a used passage is the sentence the background sentence came from. An excerpt never holds a model name.
- Step 1 says the writer received the facts "and the reference passages in step 2", not "these facts only": that would be untrue when passages were given.
- Whole tumor volume, outline area and runner-up are listed apart, because the writer never got them.
- No model or tool name on a clinical page. If the draft itself holds one, it reads "[name left out]". Tests search the API's answer and the rendered pages.
- Missing in an older report: "Not recorded for reports made before 25 December 2026", for that step only. A report with fixed sentences says that there was no draft.
- The evidence slice is made in the browser from the scan, the outline and the region map (`GET /scans/atlas-regions`): the axial slice with the most
  measured tumor in the named place, or with the most tumor when none is there.

**D212. A clinician's edits lie over the AI's text and never change it** (owner's decision, 2026-12-25).
- Table `report_edits` (migration 0012), one encrypted row per edit, only ever added. Statuses and warnings are plain columns, so they can be counted without
  opening a text. The current text is made from the stored report and the edits each time.
- Each new sentence is checked by the same checker with the same settings, against the same stored outline, in the web process: the worker may be busy for
  minutes. One outline is measured at a time, about 1.2 seconds on a made-up outline.
- A contradicted sentence gives a warning and may still be saved; the warning is stored with the edit.
- Removing a sentence is an edit and can be undone. New sentences cannot be added. Findings and impression each keep one.
- Two windows: an edit or approval names the version it was made on, and is refused if the report or its patient details changed since.
- The master key rotation script (D53, later) must also wrap the keys of both tables again.

**D213. Approval** (owner's decision, 2026-12-25).
- The clinician types a name, filled in the next time; the account behind it is in the audit log. The name is what they typed, not a checked identity.
- An edit removes the approval, and so does a change of the patient details, because they are printed on the approved report.
- Page and PDF say "AI draft, not yet reviewed" or "Reviewed and approved by <name> on <date>"; the PDF on every page in short. The disclaimer always stays. In
  an approved report the limitation reads "This report was drafted by AI for decision support."

**D214. A word check for the tumor type of an edited sentence** (owner's decision, 2026-12-25).
- The outline cannot prove a type wrong, so an edited sentence that names another type than the result gives its own warning, with the same "Save anyway".
- Words only, no model: glioma (also glioblastoma, astrocytoma), meningioma, pituitary tumor (also adenoma), no tumor. "This is not a meningioma" also warns.
- An uncertain result accepts the best guess and the runner-up (1% or more).

**D215. Best guess and runner-up also in the report and PDF** (owner's decision, 2026-12-25; extends D175).
- "Most likely glioma (62%); meningioma also possible (30%). Uncertain — specialist review recommended." Taken from the stored calibrated percentages. Not when the
  checks disagree (D191) or the type cannot be determined. The facts card and the prompt (`52d919ef151c`) are unchanged.

**D216. The flaky upload test** (2026-12-25). The fake scan was "done" at once, so the results page asked for files the fake did not have; the console-error guard caught
this only when it was fast enough. The fake scan now stays queued. The guard is unchanged and nothing is retried.

## Phase 3 - 3D tumor model (Block D, 2026-12-25)

**D217. The 3D view: surfaces made in the worker, turned in the browser** (owner's decision, 2026-12-25).
- `app/services/mesh.py`: marching cubes (scikit-image, already installed through nnunetv2, now listed by us) on the stored mask, in millimetres from the
  middle of the volume. Stored as the file kind "mesh" (migration 0013), encrypted with its own key like the mask, at most one per scan.
- It is a picture, not a measurement. The legend shows the measured volumes; nothing is computed from the surfaces.
- Smoothing alone shrank a 0.1 ml ball by 23 to 42%, so the surface is laid where it encloses the volume of the mask's voxels (tested within 5% on balls).
- At most 2 MB before gzip. No separate decimation package: the grid is made coarser until the surfaces fit.
- "Edema" is the surface of the whole tumor, see-through, with the core drawn over it in its full colour. The bare edema would have a second surface exactly on the core's.
- Opens **from the feet** with the front at the top, like the axial slices: the patient's left on the right of the screen. The request said "from above", but from
  above left and right would be swapped compared with the slices. Without a recorded orientation there are no letters (D104).
- **Outline**: no brain mask is stored, so it is the outer surface of what is bright in the T1C. "Show brain outline" only for a scan on the brain atlas grid
  (240 x 240 x 155 at 1 mm, orientation recorded); otherwise "Show head outline", because it can be the scalp. Off at first, so that the tumor is seen first.
  Known limit: the grid is checked, not the skull. A scan on that grid that still has its skull would be named "brain".
- A scan whose surfaces cannot be made is still done; only the 3D view is missing. Scans from before this: `python -m app.cli build-meshes`.
- **Export**: the surfaces are not in it. The README in the zip says they can be made again from `outline.nii.gz` and `image.nii.gz`, which are.
- Browser: three.js 0.187.0 from npm (0.188.0 was 4 days old, D10), bundled and loaded only when the view is opened. The CSP is unchanged.

## M7 finished (2026-12-25)

**D218. The Report trail as its own page, live while an analysis runs** (owner's decision, 2026-12-25).
- In the sidebar for clinicians, in place of Benchmarks. It reuses the trail of D211; the tab beside each report stays.
- Steps: MRI check, Outline, Tumor type, Facts, Writing report, Checking claims. They follow the status the pages already ask for: `GET /scans/{id}` and
  `GET /scans/{id}/report` now also give the step as a code. The report's step is stored in `reports.progress_step` (migration 0014).
- A report is asked for by hand, so after "Facts" the page shows "Write report".
- A 2D analysis takes seconds in one call and reports no steps in between: its steps are ticked together at the end.
- A step that was not needed is "Skipped", with the reason. A failed analysis shows its message and no steps, because the step it failed at is not stored.
- The picker says "report ready" but no other state, because that could be out of date while the list is open.

**D219. Model evaluations are for researchers and admins** (owner's decision, 2026-12-25; replaces the Benchmarks page of D128).
- The page is `/research`, linked only from the bottom of the dashboard. `GET /evaluations` refuses a clinician (403) through the permission module.
- It is the only page that names the models.
- The dashboard's test model notice (D85) is gone: no upload goes to the stand-in any more. Old results made by it keep their label.

**D220. The results file, version 2** (owner's decision, 2026-12-25; replaces the Phase 1 file of D159).
- `docs/benchmarks/current_models.json`: one card per model (what it does, trained on, used for, files with SHA-256) and its results (data, number of cases,
  date, source). The strict check of D128 stays. The file lists are compared with the files the app loads, and figures with the result files in `ml/evaluation/`.
- No list of limitations (owner). Each figure keeps the condition it was measured under, for example "expert outline".
- A date the run did not record is shown as "Date not recorded", never guessed.
- 2D tumor type on skull-stripped slices: 79.3% with the expert outline and 62.0% with the app's own; both shown, as a robustness test, because the app refuses such
  images (D188). The whole-image method they are compared with reached 42.7%.
- The claim extractor's held-out figures are of version 1.0; the app runs 1.2. The row says so.
- Not shown: the calibration error of the 2D type model on BRISC, which got slightly worse with the temperature (0.016 to 0.022, D185).

**D221. The processing record** (owner's decision, 2026-12-25).
- Each analysis keeps the time of each step, the processor and the SHA-256 of its model files in `analyses.model_details["processing"]` and `files`; each report in
  `reports.processing` (migration 0014). The report's part asks the local Ollama which models it holds (`/api/ps`); if it cannot say, the report is finished without.
- Shown only as one line in the audit log (one checksum over all files, times as text) and in full in "Export my data". Nothing on a clinical page.
- Analyses and reports from before this have no times.

**D222. The 3D model in the audit log** (2026-12-25; extends D217).
- `scan.model_3d_built` (size) and `scan.model_3d_failed` (a fixed reason). From `build-meshes` they are marked "command line".
- A test reads the backend's list of events and fails when one has no plain name or no filter group on the admin page.

## Owner's changes: approval, DICOM, series (2026-12-26)

**D223. Grad-CAM is not part of the app** (owner's decision, 2026-12-24).
- It is an analysis for the thesis only. The planned overlay and the shortcut test (M7 review, 2026-12-18) are dropped from the plan.

**D224. Every report says who the patient is before it is approved** (owner's decision, 2026-12-26; extends D207, D210 and D213).
- The patient rows of the header are always there, on the page and the PDF. A row without a value says "Not provided" in grey. It replaces "Not recorded" in these rows only.
- The row carries a flag for this, so the same words typed by hand are shown as a value. Damaged details still say "Could not be read".
- Patient details stay optional at upload. "Approve report" needs the name and the patient ID; age and sex stay optional.
- The server refuses the approval (409), with the scan locked, so the details cannot be removed at the same moment. Damaged details count as missing.
- The draft PDF can still be downloaded. A report approved before this rule stays approved.

**D225. Constraint names are built while a migration runs** (2026-12-26).
- `0006_reports.py` called `op.f()` when the file was imported, so `alembic heads` and `alembic history` stopped with an error. The names are now made inside the
  migration, with the same result. A test lists heads and history, and checks the names of the two constraints after going down and up.

**D226. Compressed DICOM is accepted** (owner's request, 2026-12-26; replaces that part of D63).
- Accepted: JPEG baseline, JPEG lossless (both kinds), JPEG-LS (lossless and near-lossless) and JPEG 2000 (lossless and lossy). Everything else, for example RLE or
  12-bit JPEG extended, is refused with "This series uses a kind of compression that is not supported. Export it uncompressed, or as JPEG, JPEG-LS or JPEG 2000."
- Decoder: `imagecodecs` 2026.3.6 (BSD-3), approved by the owner instead of pylibjpeg, whose JPEG part is GPL. It was in the lock file already, through nnU-Net, so no
  package was added. It decodes in the sandboxed child, one slice at a time.
- A decoder reserves the memory that the compressed data asks for. So its size, bit depth and channels are read first and must match the DICOM header, and the voxel
  limit is checked before each slice is decoded.
- libjpeg returns a picture for damaged data without an error. A JPEG must therefore be complete and hold no stray marker. Damage inside the image data that keeps this
  structure is not noticed, as in an uncompressed file. Broken files get "The compressed images of this series could not be read. ..."
- Found on the way: pydicom unpacks a "deflated" DICOM file without a limit. Such a file now has the limits of a zip.
- Tests compare each kind with its uncompressed twin: lossless exactly, lossy within 3% of the value range. GDCM reads the same made-up files with the same result.

**D227. The user picks the series when an upload holds several** (owner's request, 2026-12-26; replaces "one series at a time").
- After the upload the page of the scan lists the series: description, modality, number of images, date and a small middle slice. The user picks the T1C, the T2 or both. The
  study then goes on with these only, by the same way as before.
- One upload can hold the whole examination (a case folder whose folder names do not say T1C and T2, or one zip). The two boxes stay. A file with one series is never asked about.
- The sandboxed child reads the headers first, then writes each usable series to its own zip. Reading a 440 MB made-up examination took 9 seconds and at most 1.3 GB of its 3 GB.
- The choice deletes the other series at once. Without a choice everything is deleted 45 minutes after the upload, so that a late choice still has time in the queue before the hour is over.
- A pair that cannot be analysed together (other grid, patient or examination, or the same series twice) is refused before anything is deleted, so another can be picked. The worker
  checks the chosen files again.
- A series that is not MRI, has one image, or has uneven slices is listed with the reason, but cannot be picked.
- A description that names the patient is hidden completely, not cut: a cut one could leave half a name. A name that is in none of the patient tags of the file cannot be recognised.
- The T2 stays required (D193). Migration 0015: status `choosing_series`, file kind `series_list`, `stored_files.series_number`.

## New look and easier flow (2026-12-27)

**D228. New look, one clear way through the app** (owner's request and answers, 2026-12-27). Presentation only: no feature, API or security change.
- Look: navy sidebar, white top bar with title and main action, 10px cards without shadows, tumor types as tags. All colours are tokens (DESIGN.md).
- The old values missed WCAG AA in four places (faint text, field edges, focus ring on navy, amber on a hovered row). A test now computes the contrast from the tokens.
- The dashboard greets without a name, because an account has only an email address. The small line chart under "Analyses this month" is gone.
- Dashboard rows have one "Open" button. The links to the reports stay in History; the dashboard shows the state of a report as text.
- Research is the last item of the sidebar (researchers and admins), no longer a link under the dashboard. This changes the place given in D219, not who may open it.
- The side, regions and volume on the result page are titled "Measured from the outline", not "verified": that word belongs to the report check.
- The outline comes before the tumor type in the steps, because the analysis works in that order.
- If only the T2 of a study failed to arrive, the button still says "Upload T2 again", because only the T2 is sent.

**D229. The report starts by itself after a new analysis** (owner's decision, 2026-12-27; replaces "a report is asked for by hand" of M6 and D218 for this case).
- For a scan sent from New analysis, its page asks for the report as soon as the analysis is done, follows it, and then opens the result. "View result now" goes on at once; the report
  is still written.
- If the report is refused or fails, the result opens, says why and offers "Write report". The page never asks a second time by itself.
- The API is the same: the page sends the same request as the button. The server never makes a second report for a scan, so a reload cannot either.
- Reports wait in the worker's queue, scans before reports. One worker process does one job at a time, so only one report is written at a time. **Run one worker**: two would write two
  reports at the same time on the same GPU.
- The page must be open when the analysis ends. If it is not, the report starts when that page is next opened in the same tab, or with "Write report".
- What the browser keeps for this: the scan's random id in `sessionStorage` of that tab, removed when the report is done. Nothing about the scan or the patient.
- An analysis opened from History that was never sent from this tab gets no report by itself.

**D230. New shell: top menu, new colours, shapes by mode** (Sana's design, approved by Zukhrof, 2026-12-27; replaces the look and the sidebar of D228). Presentation only: no
feature, text, API or security change. The dashboard's new content is a later part.
- A centred top menu instead of the navy sidebar; Admin and Research come last, for the same roles as before. The title and main action moved to a row under the bar, which scrolls
  away with the page; before, they stayed in view.
- The bar is painted in the page's own colour. It does not show, but without it the page's text would run through the logo and the account while scrolling.
- Light has a blue accent, dark an orange one. Orange lies near amber and red, so it is only for the main action, links, focus and selected controls. Spinners, progress bars, the
  confidence bar and the current step used the accent before; they use the info blue now.
- Two of the design's light colours were a little below WCAG AA and are darker: `border-strong` #7A89A8 instead of #7D8CAB (2.98:1 on the page, 3:1 needed) and the verified green #147A3A
  instead of #15803D (4.38:1 on quiet boxes, 4.5:1 needed).
- The viewer is dark on a light page too. It keeps a blue accent there, and takes its corners from the page's mode.
- The browser moves what gets the focus out from under the sticky bars (`scroll-padding`). The links in the bars are excepted, or focusing one would scroll the page.
- Closing the menu panel gives the focus back to its button; the old drawer lost it.
- The dates in History are links in the normal text colour with a thin grey underline, stronger on hover and focus (Sana, 2026-12-27). Orange dates beside amber and red results
  looked like warnings. The underline is always there, because a failed or rejected scan has no other link in its row. The same in light.

**D231. New dashboard, with patient name and ID** (Sana's design; design and "patient name and ID on the dashboard" approved by Zukhrof, the owner, on 2026-12-27, who approved "Referred by" (D232) the same day; replaces D208
for the dashboard only, and the dashboard's look of D228). History still shows the ID only, never the name.
- Name and ID go only to the user who uploaded the scan. Admins and other users never get them. Without a value the page says "Not provided"; damaged details say "Could not be read", and
  the other rows stay as they are.
- All of it comes from one request, `GET /scans/dashboard`, so one loaded page writes one "viewed" audit entry with the number of scans. No entry when no name or ID is shown. Never a value.
- What this costs: the dashboard is the page most often open on a shared screen. D208 kept names off it for that reason; the owner accepted this. Locking the screen matters more now.
- "Latest 3D scan" is the newest finished one. The turning brain is a drawing, the same for everyone, and always says "Illustration, not this patient's scan". It is one picture with 72 views
  made from `brain.glb` (credits beside it), so the page needs no 3D library. It can be paused, and stands still for people who asked for reduced motion.
- The bar beside it is the model's confidence, never an "attention" map. Without a confidence value there is a short text instead of a bar.
- The patient's real slices load only after a click on Axial or Sagittal: the files are large, and each view is audited. Until then the buttons have icons, not a sample slice, which could be
  taken for this patient's.
- An account has an optional full name (Settings, Profile; migration 0016). It is shown in the top bar and on the dashboard, is in the data export and is deleted with the account. The audit log
  records that it changed, not the name. It is what the user typed, not a checked identity; approving a report still asks for a name of its own (D213). The greeting stays without a name.
- "To review" and "Approved" count finished reports without and with a valid approval. Only clinicians see them, because only they can approve (D212).
- The design says "Radiologist"; the page shows the account's real role instead, because nothing in the app knows the profession.
- The pituitary tag is purple in light, also in History. In dark it stays grey.
- No AI step, prompt, facts card or worker gets the patient's or the user's name; `tests/test_patient_privacy.py` passes unchanged.

**D232. Referring doctor on the dashboard** (part of Sana's design; approved by Zukhrof, the owner, on 2026-12-27).
- The user's card has a line "Referred by (latest 3D scan): <name>". The label names the scan, because the line stands beside the user's own name.
- The name comes from that scan's patient details. Only for the user who uploaded the scan, only for the latest 3D scan, never in the table. Without a value there is no line; damaged details say
  "Could not be read".
- It counts as shown in the page's one audit entry, also when the patient has no name and no ID.

**D233. New analysis and the pages up to the result** (Sana's design, 2026-12-27; the accent colour below approved by Zukhrof, the owner, on 2026-12-27). Presentation only: no feature, text, API or security change.
- **Approved by the owner:** the current step, the spinner and the upload's progress bar use the accent (orange in dark), and finished steps are green. This is Sana's choice and replaces that one
  point of D230. The confidence bar and the Report trail page keep the info blue.
- Two cards side by side on New analysis, the choice beside the list of series, the turning brain beside a running analysis, one card on the two pages without a result.
- Different from the pictures: the patient's name is not on the progress page, because it was never approved for it. The bar keeps its longer text ("Step 1 of 2: uploading the T1C") and the
  chosen files during an upload. "Scan not accepted" and "Analysis failed" are the page's title only, so that a screen reader does not say them twice.
- On a narrow screen what runs now comes before the brain, because the brain is only decoration. Its picture is a background: slow or missing, the steps, texts and buttons still show (tested).
- The turning brain moved to `components/illustration`, because two pages use it now. The dashboard is unchanged.
- The space kept free above the pinned bar follows the bar's real height, so a message in it cannot hide the field that has the focus.
- The result page keeps its smaller title until part 4 (D234).

**D234. Result, report and Report trail** (Sana's design, 2026-12-27). Presentation only: frontend and docs, no backend, API, PDF or security change.
- **Approved by the owner (Zukhrof, 2026-12-27), with the extra audit entries:** the key image on the report page loads by itself, after the report is shown. Each opening of a finished report now also downloads the scan and, if there is
  one, its outline. Each file is one more `scan.file_viewed` entry in the audit log and counts towards the limit of 300 files an hour. On the dashboard (D231) the scan is loaded only
  after a click, for this reason. The alternative was a "Show key image" button.
- **Different from the picture, the confidence bar:** it is blue in dark too, also for "No tumor found", where the picture has orange and green. Orange looks like our "Uncertain" colour,
  and green would look like "all clear", but the model can miss a tumor. An uncertain result keeps the uncertain colour.
- **Different from the picture, the key image:** it has the outline only, no blue region. Which region to colour is known only from the report trail, and asking for that would be a second
  "report viewed" entry in the audit log. The blue area stays in the Report trail.
- The live steps, the spinner and the number of step 5 on the Report trail have the accent, as approved for the current step and the spinner in D233. This replaces "the Report trail page
  keeps the info blue" there.
- The key image is the slice "Jump to tumor" goes to. With the real 3D models it has a cyan line for the core and a yellow one for the edema, and the caption names only the lines that are
  in it. Without a tumor: the middle slice, or the 2D image, "No tumor found, so there is no outline." and no values. No R and L on a 2D image or without a recorded orientation.
- "What the marks mean" cuts the API's own note (`verified_note`) in two and changes no word, so it cannot differ from the PDF. A note in other words is shown whole. Only the two short
  lines for "Location contradicted" and "Cannot verify" are the page's own.
- Also different from the pictures: the list of analyses keeps the reference and "report ready"; the trail keeps "Given to the report writer"; the key image says "Hemisphere", as the
  result page does. On a phone the report comes before the key image.
- In step 5 of the trail the reason of a doubtful sentence now stands under it, as in the report. The API already sent it.
- On a light page the viewer's frame is dark blue. Its colours are computed in the contrast test like all others.
- Tests changed for the layout, none weaker: the colour of the viewer's frame (`results.spec.ts`; the picture area is still checked to be black), the viewer's accent
  (`theme.test.ts`), where the note on the marks stands (`report-view.test.tsx`), the name "Open report" (`trail-page.test.tsx`), and the made-up scan in `frame.spec.ts`, which now
  has its image and outline because the report page loads them.

**D235. History, Settings and the pages before sign-in** (Sana's design, 2026-12-27). Presentation only: frontend and docs, no backend, API, database, PDF or security change.
With it the redesign, parts 1 to 5 (D230 to D235), is complete.
- **Approved by the owner (Zukhrof, 2026-12-27), the slogan:** "Brain MRI analysis, with every report checked against the tumor outline", before sign-in and on the dashboard. The design said
  "against the scan", which promises more than the check does: it compares the report with the outline.
- **Approved by the owner (Zukhrof, 2026-12-27), the privacy notice:** the words "under Your data" are gone, because Settings has no such page any more. Nothing else in it changed.
- Settings is one page. The older addresses stay, because other pages link to them; each opens the page with the keyboard focus on its card. "Sign in again" comes back to the card that asked for it.
  Known limit, as before: signing in with Google always ends on the dashboard, because the API sends the browser there. This matters most for accounts without a password.
- The theme is held once, for the account menu, the Theme card and the pages before sign-in, so they cannot differ.
- **Changed by Sana, 2026-12-28, the pages before sign-in:** one card of 915px in the middle, with the picture and the form inside it, instead of a picture beside a form in its own card. This
  replaces the layout of the pictures 3-SignIn and 4-SignUp. Her new picture was a sketch of the look: its words and its "Change" link were not taken over; every text, link and field stayed.
  The slogan is 21px instead of 26px, so that it fits on two lines. The Privacy notice link moved from under the form to under the card, beside the disclaimer.
- New with it: the theme choice (System, Light, Dark) at the top right of these pages and of the privacy notice. It uses the same cookie as before, so nothing new is stored.
- The privacy notice says "Last updated 27 December 2026", the day its text changed.
- The turning brain (906 KB) on Sign in and Create account is Sana's change to the first plan, which had a still picture only. It is asked for after the page has loaded and only from 1000px on.
  Slow or broken, the still picture (23 KB) stays and the form works. It has no "not this patient's scan" there, because there is no patient.
- Different from the pictures: the dates in History stay in the text colour (D230); the list of what a download holds keeps its sentence about failed sign-ins; "Save name" is
  outlined; the Google button keeps Google's own corners.
- In the report, a red or grey box at the start of Findings or Impression now has the same space above it as the other sections.
- Tests changed for the layout, none weaker: `security-settings.test.tsx`, `security.spec.ts`, `session.spec.ts` and `live-auth.spec.ts` look for the Settings page and its card instead of a page
  titled "Security"; `data.spec.ts` for the card instead of the link and the page "Your data"; `session.spec.ts` and `live-auth.spec.ts` also check the focus. `auth-pages.test.tsx` imports the privacy
  page from its new folder.
- Tests changed for the new card (2026-12-28), none weaker: in `signed-out.spec.ts` the Tab key now passes the three theme buttons between the product name and the email field; all four are
  checked. `settings-view.test.tsx` and `app-shell.test.tsx` get the theme from its provider, because the whole site now holds it, not the signed-in frame.

## The owner's change list, part A (2026-12-28)

**D236. Viewer size, 3D view, 2D report and Report trail** (owner's change list, 2026-12-28; plan and the points below approved by Zukhrof, the owner). No model, threshold, check, prompt, API field
or database change.
- **Viewer size (#22; changes D234).** The picture was at least 500px high and stretched to the column beside it, so the sliders were below the window on a laptop. Now the frame has the height the
  window leaves, measured on the page, and the picture takes what the controls leave. In a low window (under 820px) the title and the viewer's buttons are smaller. "Both sides end level" is given up on
  the result page. With notices above it (uncertain, no T2) the viewer fits in the window once it is scrolled to.
- **3D view (#23, #18; changes D217).** The brain or head is shown from the start; the checkbox still turns it off. It is see-through in the middle and brighter at its rim. Its surface is smoothed in the
  browser (Taubin, which keeps the size), so scans from before need no new model. **The tumor is not smoothed further.** Edema and core have the colours of the legend. The letters stand on a circle round the
  model; of two that would cover each other the one pointing more sideways stays. "Show head outline" keeps its name where it can be the scalp.
- **Edits (#9; changes D212).** "Edited by the clinician" is not on the report, its editing panel or the PDF any more. Every edit stays in the Report trail and the audit log.
- **2D report (#10; changes D205).** One note instead of the sentences about side, region and volume and the line in Limitations. "The tumor type is assessed" is left out when it would not be true: no tumor,
  type not determined (D186), checks disagree (D191). No column and no card about marks when no sentence has one; that is also so for a 3D report without a tumor. The stored report does not change.
- The PDF of a report without marks has less space between its parts and two patient rows side by side, so a 2D report fits on one page. A very long text goes on to a second page; nothing is cut.
- **"glioma..":** the clean-up of the language model's sentences let two full stops through. Now they become one there, and when an older report is shown. Three dots stay. A clinician's own words are not touched.
- **An approved report keeps its words.** What was signed must not change afterwards. A new approval stores (encrypted, beside the name) which wording was read; an approval without it is from before and
  keeps the first wording. Known limit: a version of the app from before D236 cannot read the new approvals.
- **Report trail (#14; changes D211).** With fixed sentences, steps 2 to 4 are one line with the true reason: the writer was not available, the reference library was not available, the draft could not be read
  or did not pass the safety checks, or no draft was used. Only the first says "not available". A refused draft can still be opened and read under its line.
- **Scan not accepted (#19):** the sentence with "1 in 125" is gone.
- **#12** was already right: "Change file" is there only after a file is chosen. It has a test now.
- Tests changed for this, none weaker: "both sides end level" on the result page is now "the viewer fits in the window" at three sizes; the outline is checked to be on at first and to go away; the edit is
  checked to be in the trail and not on the report; the 2D report is checked for its note and for having no dashes; the trail's notes are checked for each reason.

**D237. The focus never stays partly under the top bar** (asked for by Zukhrof, the owner, 2026-12-28). In Firefox, Shift+Tab on History could stop on a button with its upper edge under the sticky bars.
The scroll padding was right, but Firefox does not scroll at all when a part of the element can be seen already; more padding would only move that limit. So the frame round every signed-in page now
brings what gets the focus fully into view (`use-focus-in-view.ts`). Not for a mouse press (what is clicked must not move), not in dialogs and menus, and not for areas higher than half the window.
Tested on six pages in Chromium and Firefox with each control put half under the bar first. Pages before sign-in have no sticky bar.

## AI pipeline fixes and speed (2026-12-29)

Plan and the points below approved by Zukhrof, the owner. No model was trained again and no model file changed. The checker still never guesses.

**D238. Failures are told, memory is checked, new skull rule** (#17, #16, #20).
- **The 3D process threw its error text away (#17).** Three uploads of PIT_51 failed without a word in the log; Windows had recorded that it ran out of memory. Now every
  failure of a model process is logged: kind of error, place in the code, a cleaned message, free memory (`core/failures.py`). Text that could come from a file is not logged. Too little
  memory has its own message for the user (`not_enough_memory`) instead of "the scan is too large", and the free memory is checked before a study starts (5000 MB, or 3500 MB when the
  models are loaded; the 3D process uses up to 4.9 GB, and 5.4 GB for a raw scan). The limit is not set to 5.4 GB, because that would turn away stripped scans that fit; a raw scan that runs out on the way gets the same
  message.
- **Reports with fixed sentences (#16).** 13 reports since 27 December fell back because Ollama could not get memory (`failed to allocate CPU buffer`) while the 3D models were loaded. Now the 3D process
  is closed before a report when less than 6500 MB is free, and a language model that could not load gets room and one more try.
- **Skull rule (#20; changes D188).** A 2D image counts as skull-stripped when at least 98% of the background is black (was 95%) and less than 15% of the band under the edge is dark
  (was 25%). The brightness of the edge is no longer a condition: on T2 the fluid at the edge of a stripped brain is as bright as a scalp.

| Images | Should be refused | Old rule refused | New rule refused |
|---|---|---|---|
| 240 stripped slices of the demo bundle (limits chosen on these) | all | 162 | 240 |
| 12 demo images (limits chosen on these) | none | 1 | 0 |
| 120 slices with skull of the bundle's pituitary scans (limits chosen on these) | none | 3 | 0 |
| **Fresh:** 240 stripped slices of 4 other BraTS cases | all | 145 | **237** |
| **Fresh:** 90 slices with skull of 2 other pituitary cases | none | 10 | **0** |

  The 3 missed ones are a T1C slice of MEN_00010 (as PNG and as JPEG; dark band 15.5% and 15.1%) and a JPEG of a T2 slice of GLI_00000 (97.5% black). They lie just past the limits. The limits were **not** moved to
  catch them: that would be choosing them on the test images. The fresh slices with skull come from scans cropped for training (26 mm margin), not from whole heads.

**D239. Raw 3D scans get a brain mask first** (#15).
- The 3D models learned from scans without a skull. The pituitary training cases were prepared with HD-BET plus a 26 mm margin (`ml/training/prep3d_kaggle.py`; plain HD-BET kept at least 99% of the tumor in
  only 14.7% of the pituitary cases, 26 mm in 98.5%, numbers from the owner). The app now does exactly that. Before, it gave the model the whole head, and stray pieces outside the brain were outlined.
- Only for raw scans: more than 2200 mL of the T1C is not zero. Stripped scans (BraTS) skip it.
- A brain outside 500 to 2200 mL is not believed: the scan fails with `brain_not_found`. Without the model files raw scans fail with `model_unavailable`.
- HD-BET's code is Apache-2.0 and its published model files are CC BY 4.0 (Zenodo 14445620, "HD-BET v1.5 parameters"). The `dataset.json` inside names the licence of the authors' own training scans as internal; those scans
  are not part of the download. We load the files with our own checked loader (SHA-256, `weights_only`), so the `hd-bet` package is not a dependency.
- Time on the owner's laptop (CPU, no mirroring): about 3 minutes (171 to 201 s).
- As uploaded: PIT_51 has 1.7 mL tumor core and no stray pieces, before 28.8 mL core and 52.7 mL whole tumor. PIT_29 has 2.4 mL and no stray pieces. There is no expert outline for these two, so no Dice.
- PIT_101 and PIT_90, with the brain mask step switched on for them too: Dice core 0.330 and 0.886, the same as without it.

**D240. Scans are aligned to the atlas** (#13; replaces rule 6 of D144 for new results).
- Before, side and regions were read straight off the atlas when a scan was on the BraTS grid, and refused otherwise. **MEN_00071 is on that grid but nods by about 29 degrees** (overlap with the atlas 0.82; 0.95 once
  aligned), so its regions were wrong with full confidence: basal ganglia, corpus callosum and ventricles were named. Being on the grid is not proof of lying on the atlas.
- Every scan with a tumor is now aligned to SRI24's tissue map (SimpleITK, Apache-2.0; a similarity transform: turning, moving, one size factor). It runs twice from different starts. Not used when the overlap is under 0.85 or the two
  runs differ by more than 5 mm: "cannot verify". Only the position is computed; the scan and the outline are not changed.
- **A scan on the atlas grid whose brain fits there as it is keeps its own position**, without the error below: that is how the rules were tuned and tested (D148). It fits when its overlap is at least 0.85 and not more
  than 0.05 below that of the aligned brain.
- **For every other scan the error of the alignment is allowed for:** 6 mm to the sides, 12 mm to the front or back and up or down. A side or region is given only if it is true at all 53 positions tried within that error; otherwise it is
  "cannot verify", in the result and in the check of every report sentence.
- Where 6 and 12 mm come from: the difference between the aligned and the stored position in 7 cases that lie well on the atlas. 95% of the brain is within 3.7 / 10.0 / 9.4 mm, 99% within 5.4 / 12.0 / 11.7 mm, the furthest point
  7.0 / 14.2 / 14.7 mm. **Chosen on these same 7 cases**, so it shows the size of the error and is not proof for every scan.
- Tried on 8 BraTS cases: for the 7 that lie well the aligned result never contradicted the stored one, it only said less at times. A pituitary tumor is small and close to several borders, so PIT_51 and PIT_29
  get "cannot verify" although the sellar region is the likeliest (64% and 71%).
- Results from before this decision keep the location they were given.
- Time: 13 to 30 s on the CPU.

**D241. Graphics card, mirroring, loading at start-up** (#11, #21; changes D174 and D176).
- `INFERENCE_DEVICE` (auto, cpu, cuda) and `INFERENCE_MIRRORING` (auto, on, off). `auto` mirrors on a card (setting A, as validated) and **not on the CPU (setting C)**, which halves the time of the outline:

| Case | Dice core, mirrored (B) | Dice core, not mirrored (C) | Dice whole, mirrored (B) | Dice whole, not mirrored (C) |
|---|---|---|---|---|
| GLI_00000 | 0.979 | 0.979 | 0.942 | 0.941 |
| GLI_01666 | 0.758 | 0.762 | 0.920 | 0.922 |
| MEN_00010 | 0.954 | 0.954 | 0.954 | 0.953 |
| MEN_01431 | 0.889 | 0.897 | 0.781 | 0.787 |
| PIT_90 | 0.889 | 0.886 | 0.891 | 0.888 |
| PIT_101 | 0.323 | 0.330 | 0.335 | 0.337 |

- `uv sync --extra cuda --no-group cpu` installs PyTorch for CUDA. A plain `uv sync` still gives the CPU version, also in CI. Both are the same PyTorch version (2.15.0) in one lock file. uv can only do this when the CPU version is a
  default group that is left out by name, so the planned shorter command `uv sync --extra cuda` does not work.
- The 3D models load when the worker starts, if there is memory for them and the report model together; otherwise at the first 3D study.
- On a card under 12 GB the 3D models and the report model take turns. The 3D networks leave the card after each study in any case.
- `ml/evaluation/speed/time_steps.py` prints the time of every step. The times for a graphics card are estimates until it has run on Ayesha's laptop (`docs/gpu_timing.md`).

## Pituitary location (2026-12-29)

Task #32. Plan approved by Zukhrof, the owner. No model was trained again and no model file changed.

**D242. For a tumor near the sella, the sella and the middle of the head are found in the scan itself** (extends D240).
- **Why:** D240 allows for up to 12 mm of error. A pituitary tumor of 1 to 2 cm never survives that, so side and region always said "cannot verify".
- **When:** the scan does not lie on the atlas as it is, and the outline's centre is within 35 mm of the sellar region. Where the outline lies decides this. **The tumor type is never asked.** A scan that lies on the atlas (BraTS)
  is measured exactly as before, and so is a tumor whose side is sure already.
- **Middle of the head:** the plane that mirrors one half of the scan onto the other best, within 50 mm of the sella, without the tumor and 3 voxels round it. No atlas. Measured twice; both must agree within 1.5 mm.
- **Sella:** 40 mm round it are aligned once more, to the MNI ICBM 152 head (2009c, symmetric), which still has its skull. SimpleITK; ANTsPy was not needed. The tumor does not count here either. Licence of the MNI head: free to use, copy, modify
  and distribute with its copyright notice, which is kept in `mni_sella.json`. Only the part round the sella is in the repository (566 kB).
- **One sellar region.** The region map's own (D138) was laid on the MNI head: it holds the pituitary gland, its stalk, the chiasm and the space above the sella, and not the pons, clivus or temporal lobes. That is the small zone that was asked
  for, so it was kept instead of drawing a second one, and the map the glioma and meningioma rules were tuned on did not change.
- **Six starting points.** With two close ones, both could agree on a wrong place: on PIT_29 a start 12 mm off ended 24 mm away. Now the best match counts, if at least three starts lead there and no place more than 3 mm away matches at
  least 80% as well. Matches at wrong places had 36% of the best score or less, in the four scans tried. A result that moved the sella more than D240's own error is refused too.
- **Error allowed for:** the sella 4 / 5 / 5 mm (left-right, front-back, up-down), the middle 3 mm. The sellar region is given only if it is involved at all 53 positions within that. All other regions keep D240's 6 / 12 / 12 mm.
- **Midline here means that the middle runs through the tumor:** at least 25% on each side, and nowhere within the 3 mm does one side reach 90%. Lying in the sellar region is not enough. Left or right: at least 90% there at every shift.
- When any step fails, also for lack of memory, the scan keeps the answer of D240. About 35 s more on the CPU, only for these tumors.

**Which template.** Difference from the stored position at the sellar region, 7 BraTS cases, largest per direction in mm (a first version of the code; two starts were not compared here):

| Alignment | Left-right | Front-back | Up-down | Mean distance |
|---|---|---|---|---|
| Whole brain (D240) | 2.4 | 5.3 | 2.2 | 2.9 |
| Round the sella, our atlas | 2.0 | 4.9 | 5.4 | 4.5 |
| **Round the sella, MNI head (used)** | 3.4 | 4.2 | 2.5 | 3.3 |

The final code on the 4 BraTS cases with an expert outline: whole brain 2.4 / 5.3 / 2.2 mm at most, MNI head 2.7 / 3.1 / 2.6 mm, the middle 1.9 mm (2.6 mm at most in the 7). One of the four, with a tumor of 136 mL, is refused by the agreement rule.

**What this evidence is worth.**
- **There is no measured error against the true sella.** Nobody has marked it. BraTS scans have no skull, and the place they are stored at is an alignment itself.
- **On those scans the closer step is not more accurate than the whole brain's alignment.** The 12 mm of D240 is for the whole brain; at the sella that alignment differs by about 5 mm at most in one direction there. A large part of the gain comes from measuring the
  error where the tumor is, and from the scan's own middle.
- On the pituitary scans, which have a skull base, the closer step moved the sella by 3.4, 1.8 and 6.8 mm (PIT_51, PIT_29, PIT_101; furthest point). Looked at on the pictures, the new place holds the gland and the chiasm; in PIT_101 the old one lay
  too low. Claude Code looked at them, not a radiologist.
- The two templates differ from each other by 2.2 to 4.5 mm there (furthest point). That fits the error allowed for, and is no proof of it.
- Turned by up to 12 degrees and shifted by up to 10 mm, the 3 pituitary scans gave the same place within 0.5 mm and the same middle within 0.1 mm. The whole brain's alignment is as stable (0.4 mm). This is stability, not correctness.
- 4 / 5 / 5 and 3 mm were chosen from the 7 BraTS cases, before the pituitary results. **The midline rule was changed after PIT_29:** first the 25% had to hold at every shift, which refused that tumor although its centre is 0.7 mm from the
  middle. PIT_29 is therefore no independent proof of the rule.

**Results** (before: all "cannot verify", no region):

| Case | Outline | Side now | Region now | On the right |
|---|---|---|---|---|
| PIT_51 | the app's | midline | sellar region | 58% |
| PIT_29 | the app's | midline | sellar region | 56% |
| PIT_101 | the app's | **midline, but see below** | sellar region | 56% |
| PIT_101 | the expert's | right | sellar region | 100% |
| PIT_90 (training case) | the app's | midline | sellar region | 62% |
| PIT_90 (training case) | the expert's | midline | sellar region | 63% |

- **PIT_101 shows the limit.** The app outlined the bright normal gland instead of the tumor beside it (Dice 0.33, D182). The gland does lie in the middle, so the app now says "midline" where the expert's outline gives "right". Before, it said
  nothing. The location is checked against the outline; a wrong outline gets a verified location. No rule here can see that.
- Glioma and meningioma: the 4 BraTS cases with an expert outline have the same side and the same regions as before, and so
  has MEN_00071, the tilted scan of D240 (both sides, frontal lobe).
- Not run yet: the 28 pituitary test cases. `ml/evaluation/location/pituitary_location.py` does it on Ayesha's laptop or Kaggle (README beside it). Until then nothing can be said about how many of them get a side and region.
- Results from before this decision keep the location they were given.

## The owner's change list, part C (2026-12-29)

Items A to I, asked for by Zukhrof, the owner. No model was trained again. Migrations 0017 and 0018.

**D243. Dashboard and Settings: change password, no password tile, no referring doctor** (items A, C, E; replaces D232).
- Settings has a "Password" card. "Change password" sends the same email as "Forgot password": a link that works once, for 30 minutes, after which every device is signed out. No new way to change a password, so
  no new way to attack one. An account made with Google reads "Set a password".
- The dashboard's account card no longer has the password tile: it only ever said "Set".
- "Referred by" is gone from the dashboard, and the API no longer sends the name there. It stays in the report header and the PDF.
- The number of each Report trail step is in the page's text once, so a screen reader and a copy have it once.

**D244. A refused zip names its one real reason** (item F).
- `archive_unsafe` was one text for four different things. Now: paths or links that lead outside (`archive_paths`), a password (`archive_password`), an archive inside (`archive_nested`), extreme compression
  (`archive_compression`). Old results keep the old code and text.
- **Several cases in one zip** (`several_cases`): "This zip holds several cases. Upload one case folder at a time." For NIfTI case folders and, as the owner decided, for a DICOM zip with more than one patient
  ID. A missing ID says nothing, so files without one are not refused for it. One case as NIfTI files is `zip_of_nifti`.
- The safety checks of every file still come first: a dangerous zip is refused as dangerous, not as "several cases".

**D245. 2D results: one line instead of side, region and volume** (item G; changes D236).
- "This is a single 2D image: the tumor type is assessed. Side, region and volume need a 3D study." replaces three rows that could only say "cannot verify". Without a tumor there is neither the line nor the rows.
- **Only the display changed.** The facts card is the same, and a place or size that a clinician writes into a 2D report is still marked "Cannot verify".
- Reports approved before keep the words that were approved (`CURRENT_WORDING` 3).

**D246. A report that is not approved is marked as a draft** (item I).
- PDF: "DRAFT — NOT APPROVED" across every page and a red line at the top, "AI draft, not reviewed or approved. Not for clinical use." The page has the same line. The PDFs in the data export too.
- **Researchers and admins cannot approve, so their PDFs are always drafts** (owner's decision).
- Whatever is not known to be approved is a draft. The audit entry of a download says whether it was one.

**D247. A question before approving an edit that contradicts the analysis** (item D; extends D214).
- "Your edit names meningioma; the analysis found glioma (93%). Approve anyway?", with "Approve anyway" and "Go back". The same when an edit says there is a tumor and none was found, or the other way round.
- It asks and never blocks: the clinician decides, and the analysis can be wrong. Only sentences the clinician changed are looked at.
- The warning and the choice are kept, encrypted, and shown in the Report trail. The audit log has the kind of warning and the choice, never the words.
- It is a word check, not a model. It can miss an unusual way of saying something; "lesion" alone does not count as a tumor.

**D248. Profile photo** (item B; replaces "no photos" of D231).
- Optional. Added, changed and removed in Settings or by clicking the picture on the dashboard. Only its owner ever gets it: the address `/auth/me/photo` has no id in it.
- PNG or JPEG by the first bytes, at most 5 MB. **The upload is decoded in a separate process without secrets**, with a time and memory limit, and never in the web process. What is stored is a new JPEG of at most
  512 x 512 made from the pixels only, so place, camera, comments and anything hidden behind the picture are gone. The original is not kept.
- That process is started by the API, not the worker, so that the photo is there at once. The API has several threads, so the process sets its own memory limit instead of the API doing it between fork and exec.
  On Windows there is no memory limit (D54). At most two photos are decoded at a time.
- One AES-256-GCM value per account in `profile_photos`, with its own data key bound to the user. Deleted with the account; `photo.jpg` in the data export.
- The audit log says added, changed or removed, nothing about the picture. 30 changes an hour.

**D249. A 3D study is checked for being a brain, with 0.5** (item H; replaces D183).
- The 2D gatekeeper looks at five middle axial slices of the T1C before anything else runs. The study goes on when at least 3 of the 5 score 0.5 or more. Otherwise: "We could not confirm this is a brain MRI.", as for 2D; the
  cleaned images are kept so that the user can look at them, and no other model runs.
- **0.5 is the owner's decision.** The strict 2D threshold (0.99755) refused a real glioma study, which is why D183 had no gate. 0.5 is the middle of the gatekeeper's own scale and was not fitted to these cases.
- Scores per study (`ml/evaluation/seg3d/gate_trial.py`, all numbers in `results/gate_trial.csv`):

| Volume | Lowest and highest slice score | Slices passed at 0.99755 | Slices passed at 0.5 | With 0.5 |
|---|---|---|---|---|
| GLI_01666_000 | 0.98943 to 0.99971 | 2 of 5: refused | 5 of 5 | accepted |
| GLI_00000_000 | 0.99565 to 0.99934 | 4 of 5 | 5 of 5 | accepted |
| MEN_01431_000 | 0.99815 to 0.99958 | 5 of 5 | 5 of 5 | accepted |
| MEN_00010_000 | 0.99803 to 0.99942 | 5 of 5 | 5 of 5 | accepted |
| PIT_90 | 0.99856 to 0.99945 | 5 of 5 | 5 of 5 | accepted |
| PIT_101 | 0.99849 to 0.99974 | 5 of 5 | 5 of 5 | accepted |
| The same six, each changed in 5 ways (axes in another order, upside down, 5 mm slices, cut tight) | 0.57639 to 0.99996 | 16 of 30 refused | 5 of 5 each | 30 of 30 accepted |
| Made up: noise, smooth noise, gradient, box | 0.00009 to 0.00671 | 0 of 5 each | 0 of 5 each | refused |
| Made up: ball | 0.16343 to 0.20182 | 0 of 5 | 0 of 5 | refused |
| Made up: two legs | 0.10283 to 0.14309 | 0 of 5 | 0 of 5 | refused |
| Made up: trunk | 0.45933 to 0.54279 | 0 of 5 | 3 of 5 | **accepted, wrongly** |
| Made up: bottle | 0.58350 to 0.66514 | 0 of 5 | 5 of 5 | **accepted, wrongly** |

- **No real scan that is not a brain MRI was tested**: no knee, no abdomen, no CT. The made-up volumes are simple shapes, and two of the eight get through. So the check stops files that are plainly no brain; it is **no
  proof that a 3D upload is a brain MRI**, and nothing may say so.
- **No raw 3D scan (with its skull) was tested either**: all six cases have the skull removed, and there is no raw one on this laptop. The 2D gatekeeper learned from pictures with a skull, so a refusal is not expected, but it is
  not measured. PIT_51 and PIT_29 on Ayesha's laptop would show it.
- The gatekeeper's file is now needed for 3D too (`GATE2_MODEL_DIR`). Without it a 3D study fails with "model not available"; it is never skipped silently.
- The score, the threshold and the five slice scores are in the stored details and the data export; the page does not show them (D179). Older results keep "No image gate for 3D".

## M8 security (2026-12-29)

Asked for by Zukhrof, the owner. The main rule: nothing here adds a required step to sign-up or sign-in for anyone but admins. Migrations 0019 to 0021. New setting `AUDIT_HEAD_KEY`.

**D250. Two-factor: required for admins, suggested to the others.**
- Admins: `set-role` still refuses an account without two-factor, Settings still does not turn it off for an admin, and the database still refuses such an account. New: the permission module refuses the
  admin pages' requests if an admin's two-factor is off anyway, and the page links to Settings.
- Clinicians and researchers: optional, with one line on the dashboard, "Turn on two-factor (recommended)". Closing it is stored with the account (`users.two_factor_tip_dismissed_at`), so it stays closed in every browser.
- An account linked to Google never sees it, also when it has a password too. The API decides this (`suggest_two_factor` in `GET /auth/me`).

**D251. Signed out after 30 minutes without activity.**
- Only mouse, keyboard and touch count. What the page asks by itself (is the analysis done, renewing the session) does not. All tabs share the time of the last activity, so work in one keeps the others.
- At 28 minutes: "You'll be signed out in 2 minutes" and "Stay signed in". From then on only an answer counts, not a moved mouse. At 30 the page signs out and the session is revoked on the server.
- **The server has its own limit, 32 minutes** (`refresh_tokens.last_active_at`, migration 0020), for when the page cannot do it: a closed laptop, a closed browser, a copied cookie. The page reports activity at most once a
  minute (`POST /auth/activity`). So somebody who closes the browser and comes back later than that signs in again; before, the session stayed for up to 7 days.
- A running upload may finish first; afterwards there are at least 3 minutes before the warning. An analysis runs in the worker and goes on after signing out; its result is in History. The report is asked for by the page, so if
  nobody is signed in when the analysis ends, History offers "Write report".
- The token lifetimes did not change: access token 15 minutes, refresh token 7 days, a session at most 30 days.

**D252. "Remember this device for 30 days" on the two-factor code step.**
- Off unless ticked. It skips the code, never the password or Google. The 30 days are fixed; using the device does not extend them.
- The cookie `__Host-ns_device` is signed (HMAC, own key derived from `SESSION_SECRET`), HttpOnly and Secure. The server keeps only a SHA-256 of its random part (`trusted_devices`, migration 0021).
- **SameSite=Lax, not Strict**: after "Sign in with Google" the browser comes back from another site, and a Strict cookie would not be sent. The cookie alone signs nobody in.
- **Never for admins** (agreed): asking has no effect, and becoming an admin forgets the devices.
- Forgotten on: a new password, turning off or resetting two-factor, an account lock, "Sign out of all devices", "Forget all devices" in Settings.
- Of the owner's note of 2026-12-19, a list of single devices with "Forget this device" is not built: only the number and "Forget all devices".
- The audit log says when a device was remembered, when all were forgotten, and which sign-ins used one (`method: remembered_device`).

**D253. The newest audit entry is signed, outside the database** (the improvement named in D119 and D126).
- The hash chain does not show that the newest entries were deleted, nor that somebody with full rights on the database wrote the whole log anew. So the worker writes the id and hash of the newest entry to
  `STORAGE_DIR/audit_head.json` every minute, signed with HMAC-SHA256 and `AUDIT_HEAD_KEY` from `.env`.
- Before signing, the entry signed last must still be there with the same hash, and everything after it must fit together. If not, the old file stays as evidence, nothing new is signed, and the worker logs an error.
- `uv run python -m app.cli audit-verify` checks the whole log and the signed entry; exit code 1 if anything is wrong or could not be checked. `audit-sign --start-over` is for a new database or a new key.
- **What it cannot show**: changes within the last minute; changes by somebody who has both the key and the file (on one laptop that is the owner of the laptop); the file put back to an older valid one. A deleted file is
  started again, and "signing since" in it shows when. A copy on another machine would close this; that is later work.
- Without the key nothing is signed and everything else works. The button "Check the log" on the admin page still checks the chain only.

**D254. Security review, and what it changed** (`docs/security_review.md`).
- Requests other than uploads may have at most 1 MB. Before, anybody could fill the server's memory through `/auth/login`.
- The API's access log leaves out what follows the "?" of an address (Google's one-time code, the admin's search by email). Database errors leave out the values.
- HSTS is sent by the API when `APP_ENV=production`, for one year. Not on localhost, where it would force every other local port onto HTTPS (D35). Pages and API share one address, so it covers both.
- Every form says `method="post"`, so that a password never lands in the address when the page's script has not loaded yet.
- New tests read the list of routes from the app: each is signed-in only (except 16 named ones), each route of a scan answers a second account with the same 404 as for a missing scan, and each admin route refuses the other roles.
  A new route is covered without anybody remembering it.
- ZAP: the passive baseline steps with the "bare" image, because the full image needs more free space than drive C: had. No active attacks.

**D255. Too little memory is named as that, and room is made before a file is read** (extends D196 and D238).
- One BraTS case (240 x 240 x 155) failed three times on 2026-12-29 with three messages: "too large to process", "could not be read", "could not be processed". All three were the same
  thing: the computer had no memory left to hand out (Windows event 2004 at 21:02:49), with the report model holding 5.5 GB. No size limit was involved; the limits date from 14 and 24 December and allow
  17 times as many voxels.
- The unchanged reading process on a valid case, with a fixed amount of memory: 150 MB gave `unreadable`, 250 to 300 MB `too_large_to_process`, 330 to 450 MB ended it without an answer (`worker_failed`), 480 MB and more worked.
- **Room first.** D196 made room only before the 3D models, after the files were read. Now the report model also leaves memory before any upload is read when less than 1500 MB is free. This step never refuses a scan.
- **The right name.** Memory running out in the reading process is `not_enough_memory`. `too_large_to_process` is left for a process that hits its own limit (Linux only) while the computer has memory. A process that
  ends without an answer while less than 1500 MB is free counts as `not_enough_memory` too.
- **In the log.** The kind of error, the place in the code, the exit code and the free memory; never the error's text, which could quote the file. Before, nothing was logged, so the three real errors can only be shown by
  repeating them.

## A rented server for the open house (M9, 2026-12-30)

**D256. The app on a rented GPU server, behind a Cloudflare Tunnel** (`deploy/`, `deploy/RUNBOOK.md`; plan approved by the owner).
- Everything runs without Docker and systemd, because a RunPod pod is itself a container: one tmux window for each service, with a loop that starts it again. The services run as their own user `neuroscan`, not as root.
- The tunnel leads to Caddy on 127.0.0.1, which gives pages and API one address, as in development (D75). No port is open to the internet.
- **The visitor's address** comes from `CF-Connecting-IP` (`CLIENT_IP_HEADER`), only from a trusted proxy, and X-Forwarded-For is then not read. Cloudflare always writes that header itself. Default: as before.
- **`SHARED_NETWORK_FACTOR`** multiplies the limits per IP address, 5 on the server: at the event everybody shares one Wi-Fi address, and 10 new accounts an hour would stop the demonstration. Limits per account and the lockout stay.
- Emails: `SMTP_SECURITY` starttls or tls with user name and password, certificate always checked; a password without encryption is refused at start-up. Without a mail server Mailpit catches the emails on the server.
- `GOOGLE_REDIRECT_URI` may be empty: then it is `FRONTEND_ORIGIN` + `/auth/google/callback`. `APP_ENV=production` needs an https origin.
- Cloudflare's free plan refuses uploads over 100 MB. The upload page says 95 MB there (`NEXT_PUBLIC_MAX_3D_UPLOAD_MB`, read at the build); the API's limit stays 500 MB.
- New public page `/about`, the home page that Sign in with Google asks for: `/` leads to sign-in. The privacy notice names the rented server, Cloudflare and Brevo.
- The backup is one file, encrypted with a passphrase (GnuPG, AES-256): database, encrypted storage, `MASTER_KEY`, `AUDIT_HEAD_KEY`. The passwords of other services are not in it. Restoring fills a second database first and keeps the replaced data.
- **Known limits**: Cloudflare decrypts the traffic on its way, and the server belongs to a hosting company, which could read its memory. So only public demo scans there, no real patients.

**D257. From 16 GB on, both models stay on the graphics card** (changes D196, D238 and D241 for such cards only).
- Before, on every card: the 3D networks went back to normal memory after each study, and the report model could be sent away when the computer's memory was short. Under 12 GB they take turns; that and 12 to 15 GB are unchanged.
- From 15,000 MB (cards sold as 16 GB report 15,000 to 16,400) neither leaves for the other. After a study only the working memory goes back to the card. `REPORT_LLM_KEEP_ALIVE=-1m` keeps the report model loaded for good; the default stays 30 minutes.
- If the card runs out of memory all the same, the scan runs on the CPU as before (D176). Not yet measured on a real card of this size: the first practice run does that.

## Any 2D image in the form the models were trained on (2026-12-30)

**D258. A canonical picture before the MRI check** (supervisor's request; `docs/2d_input_format.md`, results and default in `docs/robust_2d_results.md`).
- With `ROBUST_2D_PREPROCESS=on` each 2D image is first brought into the training form: frame and text away, tilt corrected, head centred on a black 512 x 512 square, brightness scaled as in training (`real2d/canonical.py`).
  Then the same models, inputs, weights and thresholds as before. With `off` none of this code runs, and nothing new is stored.
- **Only what lies outside the training pictures' range is changed.** A picture that already has the training form is passed on pixel for pixel. The limits were measured on training pictures, never on test pictures.
- **0.5 and 99.5 percentiles, not 1 and 99** as first asked: that is exactly how the training pictures were made, and the request was to match the training.
- **Turned only when three signs agree** (inner structure against its mirror image, the whole head against its mirror image, the long axis), and only from 12 to 45 degrees: the models saw up to 10 to 15 degrees in training.
- The outline goes back onto the uploaded image, and its share is a share of that image.
- An image that does not look axial (little likeness to its mirror image, or a neck running out of the picture), or without a clear head, is always "uncertain". It is not refused for that. **The MRI sequence cannot be told**: no model here
  was trained to, and BRISC's own training pictures hold other sequences. So T2 and FLAIR are treated as before this change.
- The picture the models saw is stored encrypted (file kind `canonical`, migration 0022), also for a refused image, deleted with its scan, part of the data export (`image_as_analysed.png`), and shown in step 1 of the Report trail.
- **On by default**, because the rule held: on all 1,099 clean locked images no measure moved more than 0.27 points (limit 0.5). On distorted images the MRI check passes 96% instead of 76%. Tilt correction itself brings no gain.
- A picture up to 1.75 times as long as wide is not padded: the models learned such pictures stretched, and padding them failed the rule in a first version.
- The skull check looks at the upload and at the canonical picture; either can refuse.
- The price: 48% of the locked test images are now "uncertain", because they are side or front views. About a quarter of the front views is not noticed.

**D259. One picture of the scan in the PDF** (owner's request; `backend/app/reports/picture.py`).
- After the impression, half a page wide, with a fixed caption. 2D: the canonical picture (D258) if stored, otherwise the uploaded image. 3D: the axial slice of the T1C with the largest outline, turned as in the viewer; without a tumor the middle slice.
- The outline is stored on the uploaded image. For the canonical picture the conversion is made again in memory to get its map; if that does not give the stored picture, there is no picture instead of an outline in the wrong place.
- Made in memory for each PDF, never stored. A picture that cannot be made leaves the PDF without it and a warning in the log. A mask that is named but not stored is such a case: it is never shown as "no outline".
- The PDF in the data export has it too.
- **Limits**: text burned into an image is painted out only on a canonical picture, and only where it stands apart from the head. A 2D PDF now has two pages.
