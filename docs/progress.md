# Progress

Where the build stands, what was agreed, and what is next. Updated at the end of each step.
Reasons for individual choices are in `docs/decisions.md`; the rules are in `CLAUDE.md`,
`docs/SECURITY.md` and `docs/DESIGN.md`.

Last updated: 2026-12-30

## Any 2D image in the training form (D258, branch m9-server, 2026-12-30)

- [x] Step 1: what the 2D models were trained on, `docs/2d_input_format.md`.
- [x] Step 2: the canonical picture before the MRI check, stored encrypted and shown in the Report trail.
- [x] Step 3: `ROBUST_2D_PREPROCESS` (`on` or `off`) in `.env`.
- [x] Step 4: before and after on the locked test images, `docs/robust_2d_results.md`. The clean-image rule holds, so the default is on.

**Known test-order issue** (full backend run on the Windows laptop, 2026-12-30: 1 failed, 2,665 passed, 11 skipped; CI on Linux passes):
`tests/test_inference_service.py::test_the_real_server_code_with_random_weight_models` fails in the full run (twice, same place) and passes when its file runs alone (45 of 45).
Likely reason, not proven: after about 860 tests the pytest process holds over 1 GB, and the second process that this test starts cannot get enough memory to load
its models (`load_failed`, after the checksums passed); drive C:, where Windows keeps its paging file by default, was full or nearly full. No app code was changed for it.

## M0 — repository setup (done, on main)

What it gave us:
- Folders: `backend/`, `frontend/`, `ml/`, `docs/`, `.github/`.
- Local services in Docker Compose: PostgreSQL 16.16, Redis 8.12.2 (password required), Mailpit 1.35.1.
  Ports are bound to 127.0.0.1 only. Docker's disk image lives on D:.
- Backend: FastAPI app (built by a factory, `/health`), settings validated from `.env`,
  CORS limited to the frontend origin, API docs hidden in production. uv with a lock file.
- Frontend: Next.js 16.5.1 (App Router, TypeScript strict, Tailwind 4), ESLint blocks
  `dangerouslySetInnerHTML` and `eval`, Vitest. `npm run typecheck` generates route types first.
- Checks before every commit (pre-commit): gitleaks, private-key and large-file checks, ruff, mypy, bandit, eslint.
- CI on every push: backend (ruff, mypy, bandit, pytest, pip-audit), frontend (eslint, typecheck,
  vitest, build, npm audit), Semgrep (instead of CodeQL, private repo), Gitleaks. Actions pinned to commit SHAs.
- Dependabot: weekly, 7-day cooldown, minor and patch only; major versions planned by hand;
  PostgreSQL pinned below 17.
- Claude Code project settings (`.claude/settings.json`): routine commands allowed, dangerous commands
  and secret files denied, `docker compose exec` and `gh pr merge` ask first, no co-author attribution.

Commits on main: `2a2fbda` M0 setup, `845a580` CI fixes (typegen, cooldown), `3066e7e` Dependabot majors,
`23aa1cb` merge of PR #2 (Tailwind 4.3.5).

## M1 — backend core (done, on main)

Goal in simple words: people can register, confirm their email, log in, stay logged in safely,
log out, get locked out after too many wrong passwords, and reset a forgotten password.
Every step is tested. Emails arrive in Mailpit. No screens yet (those come in M4).

Built on branch `m1-backend-core` and merged into `main` through PR #6 (merge commit `4db6a0a`).
Four commits:

1. **Database**: models, migrations, hash-chained audit log, lowercase emails, UTC timestamps.
2. **Accounts**: password rules and Argon2id, register, verify email, login with delay and lockout,
   dummy Argon2 verify for unknown emails, rate limits, trusted proxy IP.
3. **Sessions**: access JWT (pinned algorithm), rotating refresh tokens with reuse detection,
   CSRF double-submit, logout and logout everywhere, constant-time token checks.
4. **Password reset, HTTPS and docs**: reset flow, Caddy with a mkcert certificate,
   no `server: uvicorn` header, CI service containers, `docs/api.md`, decisions.

### Endpoints

| Endpoint | What it does |
|---|---|
| `POST /auth/register` | Creates an unverified account and emails a verification link. Same reply whether or not the email exists. |
| `POST /auth/verify-email` | Accepts the single-use link token. |
| `POST /auth/resend-verification` | Sends a new link (rate-limited, same reply either way). |
| `POST /auth/login` | Sets session cookies. Delay after 5 failures, 15-minute lock after 10, email alert to the owner. |
| `POST /auth/refresh` | Rotates the refresh token. Reusing an old token ends the whole session family. |
| `POST /auth/logout`, `/auth/logout-all` | Ends this session, or every session. |
| `POST /auth/password-reset/request`, `/confirm` | 30-minute single-use link; a completed reset signs the account out everywhere. |
| `GET /auth/me`, `/auth/csrf` | Current user; CSRF token. |

### Agreed answers (from the M1 plan review)

1. HTTPS now: Caddy in front of the API with a mkcert certificate for localhost.
   `rootCA-key.pem` and every certificate or key file can never be committed
   (`.gitignore` and a gitleaks rule that rejects them by file name, tested).
2. The hash-chained audit table is created in M1 and records auth events. The admin page that verifies
   the chain stays in M7.
3. Lockout can be used to annoy a user (10 wrong guesses locks them for 15 minutes). Accepted: the lock
   is temporary, the owner is emailed, and password reset still works while locked.
4. No admin accounts until M2 (admins need 2FA). Registration creates clinicians or researchers only.
5. Branch `m1-backend-core`, pull request at the end. The owner installs and signs in to the GitHub CLI.
6. Four commits as listed above.

### Additions requested by the owner (each gets tests)

- **Trusted proxy IP**: `X-Forwarded-For` is believed only when the request comes from the Caddy proxy,
  so per-IP rate limits cannot be faked or shared by everyone behind one address.
- **Same response time for unknown emails at login**: a dummy Argon2 verify runs when the email does not exist.
- **Lowercase emails**: stored trimmed and lowercased; the database has a unique index on `lower(email)`
  and a check constraint that the stored email is lowercase.
- **Argon2id with OWASP parameters**: at least m = 19 MiB, t = 2, p = 1; the chosen values are recorded in `docs/decisions.md`.
- **Constant-time token comparison** (`hmac.compare_digest`), **pinned JWT algorithm** (alg "none" and
  any other algorithm rejected), and **all timestamps in UTC** (timezone-aware, database session time zone UTC).

### Status

| Step | State |
|---|---|
| Project settings, key-file protection | Done (in commit 1) |
| Commit 1: database | Done: `5d42917`, pushed to `m1-backend-core`; CI green on GitHub (32/32 tests, checked by the owner) |
| Commit 2: accounts | Done: `7cfd100` (+ `7c92792` progress); CI green on GitHub (checked by the owner) |
| Escalating lockout (owner's change) | Done: `7821a78`; CI green on GitHub (checked by the owner) |
| Commit 3: sessions | Done: `2a7946e` (+ `6160c41` progress); CI green on GitHub (checked by the owner) |
| 30-day maximum session age (owner's change) | Done: `61fd226`, pushed; CI result on GitHub not yet checked |
| Commit 4: reset, HTTPS, docs | Done: `32e6f9b`, pushed; 219 tests pass locally, ruff, mypy, bandit, pip-audit clean. CI result on GitHub not yet checked |
| Pull request | Merged by the owner: PR #6, merge commit `4db6a0a` on `main`. The Gitleaks job failed on the pull request (403 "Resource not accessible by integration": no permission to list the PR's commits); fixed as the first commit of M2 |
| Check on `main` after the merge | 219 tests pass locally, ruff and mypy clean (2026-12-13) |
| Local HTTPS on the owner's machine | Works: `.env` and `certs/` fixed by the owner; https://localhost:8443/health returns `{"status":"ok"}` through Caddy, certificate trusted, TLS 1.1 refused (2026-12-13). CI green on `main` (checked by the owner) |

What commit 1 delivered:
- Tables `users`, `refresh_tokens`, `email_tokens`, `audit_log` (migration `0001`), applied to the
  development database.
- Lowercase emails enforced in the model and the database (unique index on `lower(email)`, check constraint).
- Random UUID ids, UTC timestamps everywhere.
- Audit log hash chain with verification; the database refuses UPDATE, DELETE and TRUNCATE on it.
- Tests against a real PostgreSQL `neuroscan_test` database; CI has its own Postgres service.
- `.claude/settings.json`, and certificate and key files blocked by `.gitignore` and gitleaks (tested).

Found and fixed during commit 1:
- On Windows, `localhost` made every database connection wait about 60 seconds (IPv6 tried first).
  `.env.example` and the owner's `.env` now use 127.0.0.1 (decision D16).
- `verify_chain` left a database cursor open when it found a broken entry; it now always closes it.

What commit 2 delivered (decisions D18 to D25):
- `POST /auth/register`, `/auth/verify-email`, `/auth/resend-verification`, `/auth/login`.
  Login checks the password only; it does not create a session yet (cookies come in commit 3).
- Passwords: Argon2id m = 64 MiB, t = 2, p = 1 (about 220 ms), weaker old hashes upgraded at sign-in,
  12 to 128 characters, common or guessable passwords refused (zxcvbn score below 3), no forced symbols.
- No email enumeration: the same replies for new and taken emails at register and resend; at login,
  unknown emails get a dummy Argon2 check and the same delay and lockout (counted in Redis).
- Lockout: wait from the 6th failure (1, 2, 4, 8, 16, then 30 s), 15-minute lock after 10.
  (Changed after commit 2 at the owner's request, see below and D26.)
- Rate limits in Redis per IP and per email; 503 if Redis is down. Per-address email cap (3 an hour).
- Real client IP from `X-Forwarded-For` only behind `TRUSTED_PROXIES` (new setting, empty for now);
  uvicorn runs with `--no-proxy-headers`.
- Email links: 256-bit single-use tokens, stored as SHA-256, put after `#` in the link. Emails go out
  after the response; checked once by hand that the real SMTP sender delivers to Mailpit.
- CI: Redis service added for the tests (planned for commit 4, needed now).

Found and fixed during commit 2:
- The "account locked" email was never sent: FastAPI drops after-response tasks when a route raises an
  error, and every failed sign-in is an error reply. Sign-in errors are now returned as responses (D24).
  A test caught it.

Escalating lockout, `7821a78` (owner's change, D26):
- After the first lock (10 failures, 15 minutes), 3 more wrong passwords lock again for 30 minutes, then
  60 minutes each time (max 60). Locks at 10, 13, 16, ... failures. A successful sign-in or a password
  reset clears everything. Same schedule for emails without an account. The owner is emailed at every
  lock (before: only the first). 13 new tests, including known vs unknown email across a re-lock.

What commit 3 delivered (decisions D27 to D30):
- Login now starts a session: cookies `__Host-ns_access` (JWT, 15 minutes) and `__Secure-ns_refresh`
  (7 days, path /auth), both HttpOnly, Secure, SameSite=Strict. No token ever appears in a response body.
- JWT: HS256 pinned; "none", HS384, HS512, a wrong key, wrong or missing claims, tampering and expiry are
  all refused (tested). Every signed-in request also checks that the session is still active.
- `POST /auth/refresh`: rotates the refresh token. Presenting an already-used one revokes that whole
  session (only that one) and is audited. Failures clear the cookies.
- `POST /auth/logout` (immediate, even for a copied access token), `POST /auth/logout-all`,
  `GET /auth/me`, `GET /auth/csrf`.
- CSRF: signed double-submit token required on every POST, PUT, PATCH and DELETE, login and register
  included. Refusals still carry CORS headers.
- Constant-time comparison for refresh and CSRF tokens (PyJWT does the same for signatures).
- New setting `SESSION_SECRET` (required; the example value is refused).

Found and fixed during commit 3 (before any test run):
- The logout-all audit entry used the key "tokens", which the audit log refuses (it looks like a secret);
  renamed to "revoked".
- Changing the CSRF token at login would have left the page holding a stale token; dropped (D29).

30-day maximum session age, `61fd226` (owner's change, D31):
- A session ends 30 days after its login, however active. Refresh tokens and their cookie never outlive
  that, refresh is refused past it, and the access token stops at once. 4 new tests.
- Owner confirmed: the owner is emailed at every lock (D26).
- Single-flight refresh recorded as an M4 requirement (D32, below).

What commit 4 delivered (decisions D33 to D36):
- `POST /auth/password-reset/request` and `/confirm`: 30-minute single-use link, same reply for every
  email; completing it changes the password, clears the lockout, ends every session, confirms the email
  and tells the owner by email. A weak new password is refused without using up the link. 19 tests.
- Local HTTPS: Caddy 2.11.9 in docker-compose at https://localhost:8443, mkcert certificate from `certs/`
  (the owner creates it, see README), TLS 1.2+ only, `TRUSTED_PROXIES=127.0.0.1` (measured).
  Checked end to end with the real API behind the real Caddyfile (throwaway certificate): health,
  CSRF cookie, security headers, TLS 1.1 refused, no `Server` or `Via` header.
- No `server: uvicorn` header (`--no-server-header`); no HSTS on localhost (D35).
- Security headers on every API response, refusals included (D36). 3 tests.
- `docs/api.md`: endpoint reference for the frontend. README: mkcert and HTTPS steps.

Found and fixed during commit 4:
- A test assumed "clinician.example1" counts as weak for clinician@example.com; zxcvbn accepts it (the
  domain is not a context word). The test now uses "clinician12345", which is refused. Rule unchanged.
- Caddy advertised HTTP/3 on a UDP port Docker does not publish, and named itself in `Via`; both off.
- The API would not start on the owner's machine: `SESSION_SECRET` is not found in `.env` (see "Waiting
  on the owner"). The end-to-end check used a throwaway secret given to that one process instead.

All agreed additions from the M1 plan review are done: lowercase emails, UTC timestamps, hash-chained
audit table, key-file protection, trusted proxy IP, dummy Argon2 verify, Argon2id parameters,
constant-time token comparison, pinned JWT algorithm, HTTPS with mkcert and Caddy.

Known limits, recorded for later:
- SMTP has no TLS; fine for Mailpit, a real mail server needs STARTTLS before deployment (D24).
- The Redis failure count for an email without an account is forgotten after 24 hours without failures;
  an account's count is kept until a successful sign-in (D21).
- Development only: behind Docker every visitor appears as 172.17.0.1, and a local program could call
  127.0.0.1:8000 directly with a made-up X-Forwarded-For (D34). Revisit for any deployment.
- HSTS is not sent in development; add it in the production configuration (D35, M8).

## M2 — two-factor authentication and Sign in with Google (done, on main)

Goal in simple words: people can turn on 6-digit codes from an authenticator app (with 10 backup
codes), admins must; and people can sign in with Google. Branch `m2-2fa-google`, pull request at the end.

Agreed answers (owner, 2026-12-13):
1. New accounts through Google are allowed, with a "finish sign-up" step for consent and role.
2. Linking Google to an existing password account asks for that account's password once, plus an
   email notice.
3. Wrong 2FA codes count toward the existing lockout (D26).
4. MASTER_KEY generation is in the README, with a note to back it up outside the repository.

| Step | State |
|---|---|
| Commit 1: CI, gitleaks `pull-requests: read` | Done: `e797806`; CI green (checked by the owner) |
| Commit 2: database and field encryption | Done: `e11584d`; CI green (checked by the owner); migration applied to the development database by the owner |
| Commit 3: authenticator app (TOTP), recovery codes, admin tool | Done: `2b5f777`; CI green (checked by the owner) |
| Commit 4: Sign in with Google | Done (this commit). Owner's OAuth client is in `.env`; the start step was checked live through Caddy (303 to Google with PKCE, state, nonce, the right redirect URI; flow cookie Lax, HttpOnly, Secure, 10 minutes). The full sign-in needs the owner's Google account in a browser |
| Semgrep fix for commit 4 | Done: `2141ad8`. CI's Semgrep flagged the log line "Google token endpoint answered %s" (python-logger-credential-disclosure, because of the word "token"); only the HTTP status was logged, so it was a false positive. Reworded, no `nosemgrep` comment; Semgrep 1.189.0 with the CI configs finds 0 locally |
| Pull request | Next, after the real Google check (the owner opens it) |

What commit 2 delivered (D37 to D39): `MASTER_KEY` setting and AES-256-GCM field encryption,
migration `0002` (TOTP columns, `recovery_codes`, `external_identities`, optional `password_hash`,
admin-needs-2FA check), password sign-in for accounts without a password handled like a wrong password.

What commit 3 delivered (D40 to D44):
- `POST /auth/2fa/setup`, `/confirm`, `/disable`, `/recovery-codes`; `POST /auth/login/2fa`.
- Sign-in with 2FA in two steps (202 "code required", 5-minute single-use challenge); wrong codes
  count toward the lockout and a correct password alone no longer clears the count.
- Codes accepted once (replay refused), one step of clock drift; 10 single-use recovery codes.
- Password (or a recent sign-in) plus a code to turn it off or make new codes; other sessions end
  when it is turned on or off; emails for every change and for a used recovery code.
- `/auth/me` and login replies include `two_factor_enabled`.
- Owner command line: `python -m app.cli set-role` and `reset-2fa`.
- Checked end to end against the running API through Caddy (synthetic account): register, confirm
  email, turn the app on, sign out, password step (202), wrong code (401), right code (200).
- MASTER_KEY replaced by the owner after it appeared in the chat (nothing was encrypted with the old
  key except the synthetic test account's secret; its 2FA was reset with `reset-2fa`).

What commit 4 delivered (D45 to D48):
- `GET /auth/google/start`, `/callback`, `/pending`; `POST /auth/google/link`, `/sign-up`.
- PKCE, single-use state bound to the browser, nonce; ID token checked (RS256, Google's keys,
  issuer, audience, azp, expiry, nonce); fixed error codes only.
- Linked accounts found by Google id; linking an existing account needs its password once (counts
  toward the lockout, email notice); new accounts finish with consent and role; 2FA still applies.
- Off unless `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set; README has the Console steps.
- `has_password` in `/auth/me`. 35 tests against a fake Google (own RSA keys); none call Google.

## M3 — upload pipeline, mock inference worker, facts card (done, on main)

Goal in simple words: a signed-in user sends one scan file. The server checks its real type and size,
encrypts it straight away and queues a job. A separate worker opens it in a locked-down child process
(time and memory limits), removes all patient details, stores a clean encrypted copy and runs a mock
AI that returns the facts card. Branch `m3-upload-pipeline`, pull request at the end.
Security features are frozen: only what M3 itself needs (upload validation, DICOM de-identification,
file encryption, central permission module).

Agreed answers (owner, 2026-12-13; D50 to D55):
1. Raw uploads wait in an encrypted quarantine, deleted after processing; cleanup after 1 hour.
2. DICOM is stored as a cleaned NIfTI volume (allowlist); NIfTI text fields and extensions cleared;
   PNG/JPEG re-encoded from pixels only.
3. The worker runs on the host. Time limit everywhere; memory limit (`RLIMIT_AS`) on Linux only, so its
   test runs in CI and is skipped on Windows with a clear reason.
4. Facts card rules for "no tumor" and "not a brain MRI" as proposed; CLAUDE.md updated.
5. Master key rotation is left out of M3 (frozen) and listed under Later improvements.
6. The 0.70 "uncertain" threshold is a setting.
7. Other defaults accepted: size limits 2D 20 MB / 3D 500 MB; zip at most 2,000 files, 1 GB unpacked,
   100:1 ratio per entry, no `../`, absolute paths, links, nested zips or encrypted entries; child
   process 30 s (2D) / 180 s (3D) and 3 GB; 20 uploads per hour per account, 60 per IP; at most 2
   waiting or running analyses per user; burned-in text warning for DICOM `BurnedInAnnotation=YES`,
   secondary and screen captures, and every PNG/JPEG; everyone sees only their own scans (404
   otherwise), admins included; status polling is not audited.

| Step | State |
|---|---|
| Commit 1: permissions, tables, file storage | Done: `a19c02b`; CI green (checked by the owner) |
| Commit 2: upload endpoint | Done: `f1abd1b`; CI green (checked by the owner) |
| Commit 3: worker and safe parsing | Done: `4f0309b`; CI green, 526 passed on Linux including the memory-limit test (checked by the owner) |
| Commit 4: mock inference, facts card, docs | Done (this commit). 609 tests pass locally, 1 skipped (the Linux-only memory-limit test); ruff, mypy, bandit clean; Semgrep with the CI rule sets: no findings. CI result not yet checked |
| Pull request | Merged by the owner: PR #8, merge commit `079c8ef` on `main` |

What commit 1 delivered (D50 to D57):
- `app/core/permissions.py`: the only place role rules live; a test fails on role checks elsewhere.
- Migration `0003`: `scans`, `stored_files`, `analyses`, with check constraints on the scan state.
- `app/core/file_crypto.py`: per-file data keys wrapped by a key derived from MASTER_KEY, files
  encrypted in 1 MiB AES-256-GCM chunks; changed, reordered, cut-off and swapped files are refused.
- `app/services/storage.py`: encrypted files under `STORAGE_DIR` (new setting, default
  `<repo>/storage`, git-ignored), named by random id, written to `.part` and renamed when complete.

What commit 2 delivered (D58 to D61):
- `POST /scans`: raw body, type from magic bytes (`app/core/file_types.py`), size limits checked from
  `Content-Length` and while streaming, encrypted straight into quarantine, rate limits, at most 2
  active scans per user (checked again under a row lock), audit entry `scan.uploaded`, job queued in
  Redis (`app/services/job_queue.py`).
- `GET /scans/{id}`: status, fixed error text, facts card when done, uncertain and burned-in notices,
  disclaimer; another user's scan gives the same 404 as a missing one.
- Caddy: `/scans` bodies up to 510 MiB. Checked live through Caddy: health, CSRF refusal on POST,
  401 on GET without sign-in.
- `docs/api.md`: the two endpoints.

What commit 3 delivered (D62 to D67):
- `python -m app.worker`: takes jobs from Redis, claims each scan once, decrypts the quarantine file
  in memory, runs the sandboxed child, stores the clean image encrypted, deletes the quarantine file
  and its key, and records `scan.finished`. A sweep every minute handles interrupted, expired and
  lost jobs and orphan files. README: how to run it.
- Child process (`app/worker/child.py`): bytes in, bytes out; no database, keys or secrets; time limit,
  and on Linux a 3 GB memory limit and no core dumps.
- Parsing (`app/worker/parsing/`): zip and gzip limits (count, size, ratio, paths, links, passwords,
  nested archives); DICOM allowlist into a RAS+ NIfTI volume; NIfTI rebuilt with empty text fields and
  no extensions; PNG/JPEG re-encoded from pixels; burned-in text warning.
- New packages: pydicom 3.0.2, nibabel 5.5.0, numpy 2.4.6, Pillow 13.0.0 (pip-audit: no known
  vulnerabilities). Semgrep with the CI rule sets: no findings.
- Tests with synthetic DICOM, NIfTI, PNG and JPEG files carrying fake identifying values; the stored
  output is searched for every one of them. The memory-limit test runs only on Linux (CI) and is
  reported as skipped on Windows. Live check: the worker starts against the development database and
  Redis and sweeps without errors.

What commit 4 delivered (D68 to D73):
- `app/inference/`: the facts card contract (`contract.py`, strict models and every CLAUDE.md
  rule), the `Analyzer` interface (`analyzer.py`), the deterministic mock `mock-1` (`mock.py`) and
  the list of analyzers (`registry.py`, where Phase 3 plugs in the real models).
- The analyzer runs in the sandboxed child after cleaning; the worker checks its finding, builds
  the facts card and stores the clean image, the encrypted mask and the card in one transaction.
  Not a brain MRI: rejected with `not_brain_mri`, only the card kept. A finding that breaks the
  contract: failed with the new code `analysis_failed`, nothing kept.
- New setting `UNCERTAIN_THRESHOLD` (default 0.70, in `.env.example`), passed to the worker.
- `GET /scans/{id}` returns the whole card in the documented key order (typed for the frontend).
- `docs/api.md`: the card, its values and the mask format. `ml/README.md` points to the code.
- 84 new tests: card rules (valid and broken cards), threshold edges, the setting, mock
  determinism and coverage over 200 volumes (all labels, sides, both sides of the threshold, card
  agrees with the mask), real child end to end, every worker outcome, and the API.

Open points for the owner (D70), settled at the start of M4 (D74): every 2D image, a single DICOM
slice included, gets hemisphere `cannot_verify` and `regions` `[]`.

## M4 — frontend shell, design system, auth pages (done, on main)

Goal in simple words: real screens. People can sign up, confirm their email, sign in (with the
code step when 2FA is on), sign in with Google, reset a forgotten password and turn on 2FA with a
QR code, inside an app frame (sidebar, top bar) styled per DESIGN.md. Branch `m4-frontend-shell`.

Agreed answers (owner, 2026-12-14):
1. Frontend served through Caddy on the same address as the API, https://localhost:8443 (D75).
2. The sidebar shows every item; pages from later milestones show a placeholder.
3. Playwright in CI against a fake API, plus one live check on the owner's machine (both done in
   commit 5, D91).
4. The password strength meter (about 400 KB) is fine, loaded only on the password pages.
5. After commit 3: screenshots of the dashboard and a placeholder page, light and dark, desktop
   width, in `docs/screenshots/`; the owner reviews the design before the auth pages are built.

| Step | State |
|---|---|
| Commit 0: no location claims on 2D images (D74) | Done: `36c9260`; CI green (checked by the owner) |
| Commit 1: one address, CSP and headers, design tokens, base components | Done: `5ce3f73`; CI green (checked by the owner); owner updated `.env` |
| Commit 2: API client, single-flight refresh across tabs, session, guards | Done: `68ef885`; CI green (checked by the owner) |
| Commit 3: app frame, then screenshots for the owner's review | Done: `3a3cc6a`; design approved by the owner with five changes |
| Design review changes (D85, D86) | Done: `3e6928e`, pushed; CI result not yet checked. Placeholder text in user words; test-model notice from `GET /scans/analyzer`; breadcrumb shows the trail only for nested pages; screenshots retaken |
| Commit 4: sign-up, check email, verify email, sign-in, code step, forgot and reset password, privacy notice | Done: `d732c63`; sign-in and sign-up design approved by the owner. CI failed in Semgrep (next row) |
| Semgrep fix for commit 4 | Done: `8ef5a12`, pushed. `detect-non-literal-regexp` in `e2e/live-auth.spec.ts`: the email-link pattern was built from a variable. Now one fixed regex literal per link type, no `nosemgrep`. Semgrep 1.189.0 in Docker with the CI rule sets: 1 finding on `d732c63`, 0 after the fix |
| Commit 5: security settings, Google pages, Playwright in CI, docs | Done: `e3d3072` |
| Pull request | Merged by the owner: PR #9, merge commit `2371169` on `main` |

What commit 1 delivered (D75 to D78):
- Caddy serves the frontend and the API on https://localhost:8443; `FRONTEND_ORIGIN` changed,
  `NEXT_PUBLIC_API_URL` removed, `npm run dev` listens on 127.0.0.1:3000 only.
- `proxy.ts`: Content-Security-Policy with a fresh nonce per page request; other security headers
  in `next.config.ts`. Cache Components turned off (nonces need per-request rendering).
- Design tokens in `app/globals.css` (slate greys, #1F5FBF accent, status colours, 6/4 px corners,
  DESIGN.md type sizes, tabular figures), light/dark/system theme without a script, Inter served
  locally.
- Base components in `components/ui/`. New packages: radix-ui 1.8.3, class-variance-authority
  0.7.1, clsx 2.1.1, tailwind-merge 3.7.3, lucide-react 1.88.0, @fontsource-variable/inter 5.3.1
  (npm audit: 0 vulnerabilities).
- 18 frontend tests (CSP, nonce, proxy, headers, theme, tokens, components). Live check through
  Caddy with the production build: headers present, 9 of 9 scripts carry the nonce, `/health`
  and `/auth/csrf` reach the API.

What commit 2 delivered (D79 to D81):
- `lib/api/client.ts`: every API call; CSRF header on unsafe methods; single-flight refresh
  across tabs (navigator.locks plus a shared "last refresh" time); retry once; clear errors
  (`lib/api/errors.ts`: API texts, per-field 422 messages, Retry-After, "cannot reach the server").
- `lib/api/auth.ts`: typed calls for every account, 2FA and Google endpoint in `docs/api.md`.
- `lib/session/`: session provider (signed in / signed out / unavailable, tabs kept in step over a
  BroadcastChannel), `RequireSession` and `RedirectWhenSignedIn` guards; safe `next` paths.
- 47 new tests (65 in all), including the M4 requirement: several requests with an expired access
  token send exactly one refresh, in one tab and across two. The refresh tests ran 5 times in a
  row without a failure. The same check in a real browser with two tabs follows with Playwright
  in commit 5.
- Requirements met: single-flight refresh and CSRF header (see "Requirements for later milestones").
  The `#token` email-link pages come with commit 4.

What commit 3 delivered (D82 to D84):
- App frame for every signed-in page (`app/(app)/`): sidebar with Dashboard, New analysis, History,
  Benchmarks, Settings, and Admin for admins only; top bar with breadcrumb and account menu (who is
  signed in, theme System/Light/Dark, sign out, sign out of all devices with a confirmation); the
  medical disclaimer at the bottom of every page; skip link; below 768px the sidebar is a drawer.
- Dashboard: account facts and an empty "Recent analyses" list with one action (the list endpoint
  comes in M7), plus a line that analyses use a mock model.
- Placeholder pages (one line, one button): New analysis (M5), History (M7), Benchmarks (M7),
  Settings (commit 5), Admin (M7; other roles are told it is for administrators).
- Fix: menus and dialogs no longer break the CSP when they open (D83).
- Playwright and `npm run screenshots`; screenshots in `docs/screenshots/`: `dashboard-light.png`,
  `dashboard-dark.png`, `account-menu-light.png`, and two of the history placeholder (deleted in M7). Taken from the production build through Caddy, no console errors.
- 82 frontend tests (18 new, the old home-page test removed), eslint and tsc clean, build passes.

What commit 4 delivered (D87 to D89):
- Pages: `/sign-in` (with Sign in with Google), `/sign-in/code`, `/sign-up` (role, consent,
  strength meter), `/check-email` (resend), `/verify-email`, `/forgot-password`,
  `/reset-password`, `/privacy`.
- Email-link tokens read from after `#`, removed from the address bar, sent once.
- Strength meter with zxcvbn, loaded only on the password pages; agrees with the server on all 12
  sample passwords.
- New packages: zxcvbn 4.4.2, @types/zxcvbn 4.4.5, @fontsource/roboto 5.3.1 (npm audit: 0).
- 125 frontend tests (41 new), eslint and tsc clean, build passes. Browser checks through Caddy:
  the 9 screenshot checks with no console errors (apart from the expected 401s while signed out),
  and the live account flow against the real API and Mailpit (`E2E_LIVE=1`), which passed.
- Screenshots: `sign-in-light.png`, `sign-in-dark.png`, `sign-up-light.png`, `sign-up-dark.png`.
- Not yet: the Google link and finish-sign-up pages and 2FA settings (commit 5).

What commit 5 delivered (D90 to D93):
- `/settings` (list of settings pages) and `/settings/security`: turn on two-factor (password again,
  QR code drawn in the page as SVG, the key for typing in, a code from the app), recovery codes shown
  once with copy and download and "I have saved these codes", turn off and new recovery codes (each
  with password and code), admins cannot turn it off, sign out of all devices.
- `/sign-in/google/link` (link an existing account with its password; the code step follows when
  two-factor is on) and `/sign-up/google` (role and consent), both with the "start again" state.
- Fix found on the way (D90): a wrong password on the two-factor settings would have been sent
  twice and signed the user out; those calls now refresh only on the API's "sign in" 401.
- Playwright in CI against a fake API (D91): new job "Browser tests", 13 tests, including the M4
  requirement in a real browser: two tabs with an expired access token send exactly one refresh.
- The live check on this machine now also turns two-factor on with a real code, signs in with a
  recovery code at the code step and turns it off, against the real API: passed.
- New packages: qrcode-generator 2.0.4, jsqr 1.4.0 (dev); npm audit: 0 vulnerabilities.
- Shared pieces: role and consent fields (sign-up and Google sign-up), the "sign out of all devices"
  dialog (account menu and security page), the panel (dashboard and settings).
- 158 Vitest tests (33 new: QR decoding, the 401 rule, the security page, the Google pages), eslint
  and tsc clean, build passes, 13 Playwright tests pass (39 of 39 with each repeated 3 times).
- Screenshots: `security-2fa-setup-light.png`, `security-2fa-setup-dark.png` (through Caddy, no
  console errors).

## M5 — upload page and results viewer (done, on main: PR #10, merge commit `6de138c`)

Goal in simple words: pick a scan, watch it upload, then see its result on its own page next to a
dark viewer (2D image, or slices of a 3D volume with the tumor outline). Branch `m5-upload-viewer`,
pull request at the end. The work stops after each commit for the owner's review.

Agreed answers (owner, 2026-12-15):
1. Radiological convention: the patient's left is on the right of the screen, L and R always marked
   (never on 2D images, where a side cannot be verified, D74).
2. A folder or zip with several series is refused in M5; a series picker is a later improvement.
3. `frontend/AGENTS.md` (written by Next.js) is committed.
4. The data model must be able to hold several labelled MRI sequences per analysis later; uploading
   them is not built now (see "Phase 3 — real models" below).

| Step | State |
|---|---|
| Commit 1: image and mask endpoints, model name in the result, sequence label (D94, D95) | Done: `9c32990`; CI green (checked by the owner) |
| Commit 2: upload page (D96, D97) | Done: `f5dd5ff`. CI failed in Browser tests (next row) |
| Fix for commit 2: timing in the Google link test | Done: `1825ffa`; CI green (checked by the owner). A test race since M4, not an extra refresh by the app; see `docs/decisions.md` |
| Commit 3: results page and 2D viewer (D98 to D100) | Done: `4e17d7b`; CI green, design approved (owner) |
| Commit 4: 3D slice viewer (D101 to D103) | Done: `d86899e`; CI green, design approved (owner) |
| NIfTI files without a recorded orientation (D104) | Done: `b435db5`; CI green, approved (owner) |
| Commit 5: browser suite, live check, screenshots, docs (D105) | Done (this commit). Waiting for the owner's review |

What commit 2 delivered (D96, D97):
- `/analyses/new`: one file, several DICOM files or a folder, by button or drag and drop. Type (first bytes)
  and size are checked before anything is sent, with the API's own wording.
- A series is zipped in a background thread (fflate 0.8.4), uncompressed, files renamed `000001.dcm`, ...
  No change to the CSP was needed.
- Progress bar for both steps, Cancel, "Leave and stop the upload?", session refreshed before sending.
- After an upload the page only says that the scan is waiting to be analysed. The results page comes with
  commit 3; the upload should then go straight to it.
- Backend: a cancelled upload is no longer logged as a server error (1 new test).
- Tests: 36 new Vitest tests, 5 new browser tests in the CI suite, and `e2e/live-upload.spec.ts`, which sends an
  80 MB synthetic series through Caddy, the API and the worker, with a cancel on the way.

What commit 3 delivered (D98 to D100):
- `/analyses/<id>`: waiting and analysing with the elapsed time, then the result; an upload goes straight to it.
- Facts panel: type, confidence bar, the disclaimer directly under it, hemisphere, regions, volume. Amber banner for
  uncertain results; notices for the test model and for text burned into the image.
- Clear messages for failed, rejected, no tumor, not found, and an image or outline that cannot be loaded.
- 2D viewer, always dark: window/level, zoom, move, outline on/off and opacity, mouse and keyboard, no L/R.
- Backend: a DICOM slice without position data is no longer stored turned by 180 degrees.
- Tests: 34 new Vitest tests, 5 new browser tests in the CI suite, and a live check of a PNG and a DICOM slice from
  upload to viewer, including where the outline lands.
- Screenshots: `analysis-result-*.png`, `analysis-result-uncertain-*.png`, `analysis-waiting-*.png` (light and dark;
  a drawn head and a made-up result).

What commit 4 delivered (D101 to D103):
- 3D scans open in the dark viewer: axial, coronal and sagittal, in real proportions, by slider, wheel and keyboard.
- Letters at the edges (patient's left on the right of the screen), tumor slices marked, "Jump to tumor".
- Window/level, zoom, move, reset, outline on/off and opacity as in 2D.
- Messages for no tumor, an outline that is missing, empty or does not fit, and an image that is not available.
- Tests: unit and page tests, 3 new browser tests in the CI suite, and a live check that a DICOM series comes out the right
  way round, with the outline on the side the result names. The 80 MB series also opens in the viewer.
- Screenshots: `analysis-result-3d-light.png` and `analysis-result-3d-dark.png` (a drawn head, a made-up result).

What the orientation change delivered (D104):
- A NIfTI file that does not record its orientation gets hemisphere `cannot_verify` and no regions; the volume stays.
- The result gives the reason, and the viewer marks no directions.
- Migration 0005 (`scans.orientation_missing`). After pulling: run the migrations and restart the API and the worker.
- Tests: card rules, both codes in both NIfTI versions, the real child with and without codes, the API text, the page,
  one browser test and one live check.

What commit 5 delivered (D105):
- 6 more browser tests: rejected and failed scans, a wrong address, damaged image and outline files (2D and 3D), a
  phone-sized window, and the 3D viewer without a mouse.
- Live check: a picture without contrast is rejected, and another account gets "Scan not found" for the page, the image
  and the mask. The live upload tests share one account.
- Fixed: a limit message said the wait twice.
- `backend/tests/make_samples.py` and "Try it" steps in the README.
- Screenshots: `new-analysis-*.png`, `analysis-result-3d-no-tumor-*.png`, `analysis-rejected-*.png`.

M5 results on the owner's machine: backend 651 passed, 1 skipped (the memory limit test is Linux only and runs in CI,
D54); Vitest 244; browser suite 33 (three runs); live checks 6; Semgrep, npm audit and pip-audit: 0 findings.

### Open points carried into M6

1. **Report page and PDF** must show the disclaimer next to the result (below), and also the "uncertain" label and the
   test-model notice: a PDF leaves the app, so it has to say these things itself.
2. **Reports without a location.** For 2D images (D74) and files without a recorded orientation (D104) the report must not
   name a side or a region, and gives the reason instead.
3. **The sequence label `t1c` is an assumption** (D94). The report must not state it as a fact.
4. **Report files** are encrypted at rest, rate limited, and views and downloads are in the audit log (SECURITY.md,
   "At rest", rate limits and audit log).
5. **No list of scans until M7.** A result, and in M6 its report, is reached by its address or right after the upload.
6. **Not tested:** browsers other than Chromium, touch screens, and volumes near the limit (640 MB unpacked). The largest
   opened so far is 160 MB unpacked.
7. **Development data:** scans analysed before D100 and D104 keep their old orientation or side.

## M6 — report page and PDF export (done, on main: PR #11, merge commit `b94dd66`)

Goal in simple words: a finished scan gets a "Write report" button; the report opens on its own page, with a status on
every sentence, and can be downloaded as a PDF. Branch `m6-report-pdf`, pull request at the end. The work stops after
each commit for the owner's review.

Agreed answers (owner, 2026-12-15):
1. The mock writer names a wrong side on purpose in about 1 in 4 reports, marked as a test fault in the stored data.
2. A report is started with a button, not by itself after each analysis.
3. A contradicted sentence stays in the PDF, marked, with its evidence and a warning at the top.
4. The gatekeeper message changes now: "We could not confirm this is a brain MRI."
5. Report format of the RAG work package; the checker also gets the mask file; one list of regions.

| Step | State |
|---|---|
| Commit 1: report backend (D106 to D111) | Done: `8ff3b2e`; CI green, approved (owner) |
| Commit 2: PDF export, report schema (D112 to D114) | Done: `8c468a3`; CI green, approved (owner) |
| Four sentence statuses (owner's review of commit 2, D115) | Done: `b09a996` |
| Commit 3: report page, with screenshots for the design review (D116) | Done: `ab7bcb9`; CI green, design approved with three changes (owner) |
| Commit 4: design changes, browser tests, live check, docs (D117, D118) | Done: `12b587d` |
| Pull request | Merged by the owner: PR #11, merge commit `b94dd66` on `main` |

What commit 1 delivered (D106 to D111):
- `app/reports/`: the report format, the writer and checker interfaces, and the mock of each.
- `reports` table (migration 0006), worker job with its own queue, and the sweep for stuck and lost reports.
- `POST` and `GET /scans/{id}/report`; `GET /scans/{id}` also tells the report's status. Own reports only, encrypted, 20 an
  hour per account, audited.
- The open points carried over from M5: 2, 3 and 4 are met for the backend.
- After pulling: run the migrations and restart the API and the worker.

What commit 2 delivered (D112 to D114):
- `GET /scans/{id}/report/pdf`: own finished reports only, limited, audited, never stored.
- Disclaimer and test-model notice on every page; "uncertain" and the warning about contradicted sentences at the top.
- `report.schema.json` and `check_report.py`, to check a report file without the app (`docs/api.md`).
- Sample PDFs from made-up results: `uv run python -m tests.make_report_samples ..\out` from `backend/` (`out/` is not in git).
- After pulling: `uv sync` in `backend/` and restart the API. No migration.

What commit 3 delivered (D116):
- `/analyses/<id>/report`: write, wait, read, try again after a failure, download the PDF; light, dark and phone width.
- "Write report" or "Open report" on the result page; breadcrumb "Analysis result / Report".
- 17 new Vitest tests. Screenshots: `report-*.png`, `report-2d-*.png`, `report-waiting-*.png`, `report-phone-*.png`, and the
  `analysis-result*.png` ones taken again because of the new button.

What commit 4 delivered (D117, D118):
- Evidence always under its sentence (DESIGN.md changed), sidebar as tall as the page, only the page name in the breadcrumb on phones.
- Browser suite: 8 new tests; the report page also in Firefox and with touch (55 runs in all). CI installs Firefox too.
- Live check from upload to PDF: page and PDF say the same, the disclaimer is on every page, another account gets 404.
- Screenshots taken again: `report-*.png`, `report-2d-*.png`, `report-phone-*.png`, and `analysis-rejected-*.png`, which still
  had the message from before D111.
- Not tested: Safari, real phones, volumes near the size limit (M8).

Plan for the open points carried over from M5 (list above): 1 with the PDF and the page; 5 by a link on the result page;
6 the report page also in Firefox and with touch, large volumes in M8; 7 nothing is deleted, new uploads are used for
checks and demos.

## M7 — history, export, deletion, admin, research page, report trail (done)

Goal in simple words: find old scans, take all your data with you, delete a scan or the whole account; admins get users
and the audit log; a page for measured accuracy. Branch `m7-history-data-admin`, pull request at the end. The work stops
after each commit for the owner's review.

Agreed answers (owner, 2026-12-16; D119):
1. Admins are made and removed on the command line only. The admin page switches clinician and researcher, and resets 2FA.
2. An admin gives up the admin role before deleting their own account.
3. The outside record of the audit log is left out (Later improvements). The hash chain and "Verify chain" stay.
4. Benchmarks: the owner provides a checked file with real offline results from Kaggle (2D classifier and gatekeeper)
   before commit 5. Every figure is labelled "Offline evaluation on Kaggle, not the model running in this app", with
   model, dataset, number of cases and date. Until then the page says "No benchmark results yet."

| Step | State |
|---|---|
| Commit 1: history, deleting one scan, dashboard (D119 to D121) | Done: `d10460c`; CI green, design approved (owner) |
| Commit 2: export my data, orientation fixes (D122) | Done: `8f16a27`; CI green, approved (owner) |
| Commit 3: delete my account; export asks for the password and holds the own security log (D123, D124) | Done: `08616bc`; CI green, approved (owner) |
| Commit 4: admin page and audit log (D125, D126) | Done: `9d68860`; CI green, design approved (owner) |
| Owner's review of commits 1 to 4: failed sign-ins exported without IP, build order, Phase 3 list, Firefox test (D127, D129) | Done (in commit 5) |
| Commit 5: benchmarks, browser tests, live check, docs (D128, D129) | Done: `af80624` |
| Owner's decision: no benchmark results until Phase 3, results file deleted (D130) | Done (this commit). Waiting for the owner's review |
| Pull request | Next, after the review |

The Firefox report test that failed 1 in 10 (open after commit 4): cause found, a machine with every core busy, not the app
(D129). The local browser suite now runs with 2 workers, as in CI.

What commit 1 delivered:
- `GET /scans` (pages and filters), `GET /scans/summary`, `DELETE /scans/{id}`.
- `/history`: table, filters in the address, "Show more", delete after a question. Dashboard: newest five, three counts.
- "Delete scan" on the result page; breadcrumb "History / Analysis result / Report".
- Screenshots: `history-*.png`, `history-phone-*.png`; `dashboard-*.png` and the result and report ones taken again.
- After pulling: run the migrations (0007, an index only) and restart the API and the worker.

What commit 2 delivered (D122):
- "Your data" in Settings: one zip with the account, scans, results and reports (`GET /auth/me/export`).
- Both orientation fixes found while planning: a single DICOM slice without position data is marked, and the outline of a PNG or
  JPEG no longer claims a known orientation. The export says whether the orientation is known, and that the sequence is not.
- A reply that breaks off halfway can no longer look complete (middleware rewritten, same rules).
- History and dashboard: "Write report" instead of "None". Privacy notice updated.
- Screenshots: `your-data-*.png`; `history-*.png` and `dashboard-*.png` taken again; `placeholder-history-*.png` deleted.
- After pulling: restart the API and the worker. No migration.
- Not checked live yet (real API behind Caddy, large account): part of the live check in commit 5.

What commit 3 delivered (D123, D124):
- "Delete your account" in Settings, Your data (`POST /auth/me/delete`): password, code if 2FA is on, and a box to tick.
- The export is now `POST /auth/me/export`: it asks for the password (and code), and holds `security-log.json`.
- SECURITY.md section 11, the page text and the privacy notice say so.
- Screenshots: `delete-account-*.png`; `your-data-*.png` taken again.
- After pulling: restart the API and the worker. No migration.

What commit 4 delivered (D125, D126):
- `/admin`: accounts with search, "Change role" and "Reset two-factor" (both ask for the admin's password and code).
- `/admin/audit`: the audit log in words, filters, one account's log, "Verify log". No outside record (D119).
- Privacy notice: what administrators can see and do.
- Screenshots: `admin-accounts-*.png`, `admin-reset-*.png`, `admin-audit-*.png`, `admin-audit-phone-light.png`.
- After pulling: restart the API. No migration. To try it: `uv run python -m app.cli set-role --email ... --role admin` (2FA on first).
- Commits 3 and 4 are not checked live yet (real API behind Caddy): part of the live check in commit 5.

What commit 5 delivered (D127 to D129):
- `/benchmarks` shows `docs/benchmarks/phase1_offline_results.json` through `GET /evaluations`, which refuses a file that fails
  any check. Every row has its model, dataset, cases, date, Kaggle notebook and the label "Offline evaluation on Kaggle, not
  the model running in this app"; the limitations and the meaning of each metric are below. "No benchmark results yet" without a file.
- The export leaves out the IP address of failed sign-ins, locks and reused sign-in tokens (D127).
- Live check `e2e/live-data.spec.ts` (`$env:E2E_LIVE="1"`): new account, a failed sign-in from another browser, upload, Benchmarks,
  export (the zip read back: the scan's files, the failed sign-in without address, sign-ins with it), delete, sign-in refused,
  no rows left for the scan or the account. Passed behind Caddy on 2026-12-18. This also covers the live checks left open by
  commits 2 to 4, except the admin page (checked in the browser suite against the fake API only).
- Tests: 22 new backend tests (benchmarks) and one for D127; 6 Vitest tests; 3 browser tests (Chromium).
- Screenshots: `benchmarks-*.png`, `benchmarks-phone-*.png`; `your-data-*.png` and `delete-account-*.png` taken again (new
  sentence on the Your data page).
- After pulling: restart the API and `docker compose restart caddy` (new path `/evaluations`). No migration. New setting
  `BENCHMARKS_FILE` (empty = the committed file).
- Not done: a model card (Phase 3); Safari and real phones, as before.

After commit 5 (owner's decision, 2026-12-19; D130):
- `docs/benchmarks/phase1_offline_results.json` is deleted. No benchmark results in the app until the real models are integrated:
  the page says "No benchmark results yet". The Phase 1 results are kept outside the repo and come back in Phase 3.
- Kept: the page, `GET /evaluations`, the file check and `BENCHMARKS_FILE`. Browser tests use made-up figures for the layout.
- Screenshots `benchmarks-*.png` and `benchmarks-phone-*.png` taken again (empty page).
- After pulling: restart the API. Nothing else.

### Plan change: M8 after Phase 3 (owner, 2026-12-16)

M8 (final security testing, performance and documentation) moves to after the Phase 3 integration of the real models, RAG and
LLM, claim extractor and CGVM, so that it tests the finished system. The automatic CI checks stay on every commit.
Order now: M7, Phase 3, M8.

## Phase 3 — real models, RAG report, claim extractor, CGVM (in progress)

Step 1, the claim extractor. Goal in simple words: the checker reads each report sentence properly. It finds every claim
(where, how big, whether it crosses the midline), knows when a sentence says "not" or "possibly" and to which words that
applies, and leaves out things that only look like claims (midline shift, the horns of the ventricles). Every claim gets its
own status, shown under its sentence on the page and in the PDF. Branch `phase3-claim-extractor`, from `main`.

Agreed answers (owner, 2026-12-19; D133):
1. A negated claim is contradicted when the outline shows exactly what it denies; otherwise cannot verify.
2. Hedged claims are checked like definite ones and marked "hedged".
3. Size and midline crossing cannot be verified by the mock checker (not on the facts card).
4. The evaluation also lists sentences labelled with no claims that got one anyway.
5. The held-out test set is given by the owner after the freeze; it is run once.

| Step | State |
|---|---|
| Extractor, stored claims, checker, page and PDF, evaluation script (D131 to D134) | Done (this commit), tagged `claims-extractor-frozen` |
| Held-out test set, run once on the frozen code (D135) | Done: all types P 98.5%, R 99.0%, F1 98.8%; 3 false alarms in 51 no-claim sentences; 8 mismatches |
| v1.1: "both" for plural regions, midline shift never a size (D136) | Done, tagged `claims-extractor-v1.1`; dev and held-out 100.0%, not a fair held-out score |
| Fair test of v1.1: real LLM report sentences from Ayesha, labelled first, run once (D150) | Done: all types P 100.0%, R 93.5%, F1 96.6%; 0 false alarms; 9 misses ("midline", "bilateral" alone) |
| v1.2: "midline" and "bilateral" alone as side claims (D151) | Done, tagged `claims-extractor-v1.2`; dev, held-out and LLM sets 100.0%, not a fair score |
| Next fair test of the extractor: new sentences, labelled first, run once | Waiting for new sentences |

What step 1 delivered:
- `backend/app/reports/claims.py`: `extract(sentence)` gives location, volume, size and midline-crossing claims with polarity,
  certainty and character span. Region words in the one list (`app/inference/contract.py`), now with the synonyms.
- `SentenceCheck.claims` with a status per claim; the mock checker judges claim by claim; older reports open with no claims.
- Page and PDF: one line per claim under its sentence, the same words in both.
- `ml/evaluation/claims/eval_claims.py`: precision, recall and F1 per claim type and per field, false alarms, every mismatch.
- Dev set (178 sentences): 100.0% for every type and field, 0 false alarms. Built on it, so not the reported number.
- Tests: 78 for the extractor and the evaluation (sentences written for the tests), checker, PDF and page tests updated.
  Backend 1017 passed, 1 skipped (Linux only, D54); Vitest 297; browser suite 67; Semgrep (CI rule sets): 0 findings.
- After pulling: restart the API and the worker. No migration, no new package.
- Found on the way: Vitest fails to load every file ("reading 'config'") when started from Git Bash as `/d/project/...`;
  from PowerShell (`D:\project\...`) it passes. Probably the drive letter's case loads Vitest twice. Not a code problem; run the
  frontend tests from PowerShell.

Held-out result (D135; held-out, run once, frozen code at tag `claims-extractor-frozen`, commit `403ba9b`, nothing changed
before or after): 464 sentences never seen while building. Full output in `ml/evaluation/claims/results_test_frozen.txt`.
- Detected: location, volume and midline crossing 100.0% P/R/F1; size P 93.8%, R 100.0%, F1 96.8%.
- Exact: location 98.8% P/R/F1; all types P 98.5%, R 99.0%, F1 98.8%.
- Fields: side 98.8%, region 100.0%, polarity and certainty P 99.4%, R 100.0%, F1 99.7%.
- 3 false alarms in 51 no-claim sentences.
- Two kinds of error: "the frontal lobes are both involved" not read as bilateral (5), and "midline shift measures 10 mm
  toward the left" read as a 10 mm tumor size (3). Not fixed: any fix is new work and must be judged on new sentences.

v1.1 (D136; tag `claims-extractor-v1.1`): fixes the two kinds of held-out error. "Both" after a plural region is bilateral
("the temporal lobes are both affected"), not after a list of regions; a midline shift is never a size or volume, however it
is written, while the mass's own size next to it is kept. 22 new test sentences.
- v1.1, after seeing the held-out errors: not a fair held-out score. Dev 100.0% and held-out 100.0% for every type and field,
  0 false alarms, 0 mismatches (`results_dev_v1.1.txt`, `results_test_v1.1.txt`). The v1.0 number to quote stays D135.
- Next fair test: real report sentences from the local LLM (Ayesha), labelled before running, run once.
- Tests: backend 1039 passed, 1 skipped (Linux only, D54); Vitest 297; browser suite 67 (2 workers).

Step 2, the real checker (CGVM), part 1: the atlas region map and mask facts. Goal in simple words: a map that says,
for every point of a standard brain, which of the app's 12 regions it belongs to and on which side; and a function
that lays a tumor outline on that map and says where the tumor is, how big it is and whether it crosses the midline.
No LLM, the same answer every time. The checker that compares report sentences with these facts is the next part.
Branch `phase3-cgvm`, from `main`. Decisions D137 to D142.

Agreed answers (owner, 2026-12-20):
1. Midline: at least 50% of the tumor in midline structures, whatever its size; otherwise bilateral needs a real
   amount on each side (1 mL each).
2. Midline crossing: yes if the smaller side has 1 mL or 10%; no if under 1% is across and the tumor is 5 mm from
   the plane; otherwise uncertain.
3. Keep 1 mL for "involved" as a starting value.
4. `check_alignment.py` is run on one real case together.
5. Label map plus scheme: BraTS 2021, BraTS 2023, our Dataset501; binary masks use the whole tumor and say so.
6. Both diameters, 3D and axial; a size claim will count as verified between them with 5 mm either way.
7. Atlas from the pinned GitHub copy with SHA-256 checks; the official NITRC zip is compared when the owner has it.
8. A flag for voxels filled by the nearest region; each region's evidence gives the tumor's share in them.

| Step | State |
|---|---|
| Download and build scripts, 12-region map, label table, README, figures (D137, D138) | Done (this commit) |
| Orientation and grid check (D139), mask facts (D140, D141), unit tests | Done (this commit) |
| `check_alignment.py` on one real BraTS case | Waiting: run together with the owner |
| Official NITRC `sri24_labels_nifti.zip`, voxel-by-voxel comparison | Waiting for the owner's download |
| The checker: report claims against mask facts, with evidence per claim (D143, D144) | Done (this commit); not switched on |
| CGVM evaluation with injected mistakes: script, Kaggle bundle, tuning rule (D146, D147) | Done (this commit) |
| Tuning run on Kaggle (20 cases), chosen setting recorded (D148) | Done: setting 26, catches 95.0%, flags 0.8% (core); whole tumor flags 31.8% |
| Test run on Kaggle (100 cases), run once, results committed (D149) | Done: core caught 96.6%, flagged 0.3%; whole tumor flagged 29.1% |
| Switch the app to the real checker | Waiting: needs uploads registered to SRI24 (see Phase 3 requirements) |

What part 1 delivered:
- `ml/atlas/download_sri24.py`, `build_regions.py`, `render_figures.py`, `check_alignment.py`.
- `backend/app/cgvm/atlas/`: `sri24_regions12.nii.gz`, `sri24_regions12_flags.nii.gz`, `regions12.json`, README
  (source, CC BY-SA licence, what is defined by hand).
- `backend/app/cgvm/`: `atlas.py` (label values, loader), `orientation.py` (RAS+), `thresholds.py` (every number),
  `mask_facts.py` (the function).
- Figures: `docs/figures/sri24_regions12_{axial,coronal,sagittal}.png`.
- Gaps in the atlas and their fixes are listed in D138: fourth ventricle and sellar region defined, corpus callosum
  widened, about 15% of the brain filled from the nearest region and flagged.
- Not changed: the mock checker, the facts card, the app.
- New setting `BRATS_DIR` (in `.env.example`, empty). New package `scipy`. After pulling: `uv sync` in `backend/`.
- Tests: 56 new (synthetic volumes only). Backend 1095 passed, 1 skipped (Linux only, D54); ruff, mypy, bandit clean;
  pip-audit: no known vulnerabilities. Frontend unchanged.

What part 2 delivered (the checker, D143 to D145):
- `backend/app/cgvm/checker.py`: `CgvmReportChecker` (`cgvm-1`), same interface as the mock; listed in the registry,
  not the default. Rules in D144; tolerances in `thresholds.py`.
- `ClaimCheck.evidence` (`ClaimEvidence`): the numbers behind each claim's status, for a later Verification page.
  Empty for the mock and older reports. Page and PDF unchanged.
- Tests: 70 new (synthetic masks). Backend 1175 passed, 1 skipped (Linux only, D54); ruff, mypy, bandit clean.
  No migration, no new package.

Step 3, the real 2D models. Goal in simple words: a JPG, PNG or single DICOM slice is now checked by the trained
gatekeeper ("is this a brain MRI?") and classified by the trained 4-class model (5 models averaged). 3D scans stay on the
test model, and the page says so. Branch `phase3-real-2d`, from `main`. Decisions D152 to D159.

Agreed answers (owner, 2026-12-23):
1. Training scripts in `ml/training/`; a DICOM slice uses the training percentile scaling (0.5/99.5), marked untested;
   a grey JPG as 3 identical channels is only noted.
2. Evaluation dates: gatekeeper 2026-12-15 (Kaggle notebook738aba0cc8), classifier 2026-12-18 (Colab,
   NeuroScanAI_2D_4class_Colab).
3. A refused scan keeps its cleaned image and shows "We could not confirm this is a brain MRI" with the score; no
   "analyse anyway" button; the facts card rule is unchanged.
4. Never "checksums match": the label says the app runs the files of that run and shows their SHA-256; today's SHA-256
   values are the reference from now on.
5. Model files in `D:\models` (outside the repository); `.env` points there; `/models/` is git-ignored as a safety net.

| Step | State |
|---|---|
| Inference process, routing 2D to the real models, 3D on the mock (D152) | Done (this branch) |
| Manifest, checked loading, no fallback (D153); preprocessing as in training (D154) | Done (this branch) |
| 2D result without outline (D155); refused scan keeps image and score (D156); `model_details` (D157) | Done (this branch) |
| Tests with random weights, local test with the real weights (D158) | Done (this branch) |
| Benchmarks page with the real offline results (D159) | Done (this branch) |
| A real DICOM slice through the app, compared with a JPG of the same image | Dropped: 2D takes PNG and JPEG only (D192) |
| 2D segmentation (an outline for 2D) | Done in M-2D (D185) |

What step 3 delivered:
- `backend/app/inference/real2d/`: manifest, loading, preprocessing, prediction. `backend/app/worker/inference_server.py`,
  `inference_client.py`, `inference_protocol.py`: the inference process. Migration 0008 (`analyses.model_details`).
- Result page: the models and their stored checksums, "No outline: 2D segmentation not available yet.", and for a
  refused scan the image, the score and the threshold. Dashboard: "3D scans currently use a test model (mock-1)...".
- Benchmarks page: 5 results from `docs/benchmarks/phase1_offline_results.json` with dataset, n, evaluation date and
  notebook, the label, and each model file's SHA-256.
- New packages: torch and torchvision (CPU builds, from the PyTorch index), timm. New settings `GATE2_MODEL_DIR`,
  `CLS4_MODEL_DIR` (in `.env.example`, empty). CI's pip-audit now audits torch under its PyPI version; Semgrep skips
  `ml/training/` (notebook scripts the app does not run).
- Live checks on this computer with the real files: models ready in about 35 s, one picture in under 0.2 s on the CPU;
  synthetic noise, black and ellipse pictures are refused by the gatekeeper; the same answer every time.
- Tests: backend 1268 passed, 6 skipped (5 real-weights tests without `RUN_REAL_MODELS=1`, 1 Linux only); the real-weights
  test 5 passed locally; ruff, mypy, bandit clean; Semgrep (CI rule sets): 0 findings. Vitest 300; browser suite 67.
- pip-audit: Pillow 13.0.0 has CVE-2026-137940 with no fixed version yet (unchanged from `main`). Ignored in CI
  temporarily by the owner's decision (D160): recheck weekly, remove when a fixed Pillow is released.
- After pulling: `uv sync` in `backend/`, `alembic upgrade head`, set the two folders in `.env`, restart the API and the
  worker. `GET /scans/analyzer` answers per kind of upload now.

## Phase 3 - RAG integration

Step 4: finish the retrieval work and put the real local LLM report writer into the app. Goal in simple words: the
report is written by the local model (llama3.1:8b in Ollama, never a cloud model), using passages from the 40-paper
library, and the app's own code makes sure every side, region and volume comes from the facts card. Branch
`phase3-rag-integration`, from `main`. Decisions D161 to D164.
Who did what: Ayesha Tariq built the RAG package (PR #19: `ml/rag/`, index, hybrid search, prompt, checks, 38 test
cards). The strict retrieval test, the rating and the integration are by Zukhrof Naveed with Claude.

If this was compacted or started fresh: read this section and `git log`, continue from the next open step. Never redo
a finished step and never re-rate passages.

Part A, retrieval:

| Step | State |
|---|---|
| A1 `ml/rag/.venv` (Python 3.11), requirements, index built | Done: 40 papers, 728 chunks, same ids and text as the rated passages (only invisible characters differ) |
| A2 Strict retrieval test scored once (D161) | Done: tumor cards v1 P@4 0.167, hit@4 0.667; v2 0.561, 1.000 (`ml/rag/strict_retrieval_results.json`) |
| A3 Decision: v2 search without the look-alike slot; never side or region in a query (D161) | Recorded; the code changes in A5 |
| A4 Junk filter in `build_index.py` (D164): shown to the owner, then rebuild | Done: rebuilt, 728 -> 668 chunks. Rated-2 check: all 27 still in the index; v2 card top 4 keeps 4 of 7 (each tumor type lost one to an unrated passage); all searches 20 of 27 (D164) |
| A5 One copy of the search, prompt and checks in `backend/app/rag/`; `ml/rag/` scripts as thin wrappers | Done: `search.py`, `prompt.py` (fingerprint test: 5d3b76e0b6f6), `checks.py`, `tests/test_rag.py`; the rated-2 check gives identical output on old and new code |
| A6 Caption filter (owner's decision on the D164 question), rebuild once, `strict_retrieval_test.py run` | Done: 383 caption blocks dropped, 668 -> 614 chunks. First rating file (156 rows, dc4185b4f83b) replaced before rating: v2 still had the look-alike slot |
| A6b The test's v2 is the app's search (`search_card` imported from `backend/app/rag/search.py`); run again | Done: `retrieval_for_rating.csv` 140 rows (112 question, 16 v1 card, 12 v2 card passages; 102 chunks, new ids), fingerprint a92f1f733c1a, handed to the owner for the independent rater |
| A7 Rated file scored once, result recorded in D164 | Done: 33 tumor cards v1 P@4 0.053, hit@4 0.212; v2 0.364, 1.000 (was 0.561 before the filters); questions 0.179, 43 of 112 rated 0. Owner: keep v2 and both filters |

Part A is done. Part B, integration into the app: owner's "go" on 2026-12-23 (answers in D163).

Part B, integration. The plan of 2026-12-23 was agreed in a conversation and not written down; these steps are
rebuilt from D161 to D164 and the code, so the plan now lives here.

| Step | State |
|---|---|
| B1 Local-only Ollama client `app/rag/llm.py`: loopback host checked at start-up, socket guard, no proxy, no redirects, timeouts; settings `OLLAMA_HOST`, `REPORT_LLM_MODEL`, `EMBED_MODEL`, `REPORT_LLM_TIMEOUT_S` | Done: `tests/test_rag_llm.py`; the real-model test waits for the owner's rerun (see notes). Follow-up (D165): cloud model names (":cloud", a "-cloud" tag) refused at start-up and per request |
| B2 The library in the app: `build_index.py` writes a vectors file (embedding model name, chunk-file fingerprint); the app ranks it exactly in numpy and refuses a mismatch; no ChromaDB (D165) | Done: `vectors.npz` (git-ignored) rebuilt, `chunks.jsonl` byte-identical; all 31 test searches (3 card searches, 28 questions) give exactly the rated top 4 (A7); the app refuses another embedding model, a changed chunk file, other ids, a damaged file or a pickle; setting `RAG_INDEX_DIR` (default `ml/rag`); ChromaDB left the backend and `ml/rag/requirements.txt` |
| B3 Report format: background sentences and source details (title, year, page) stored with the report; page and PDF show them | Done: `Report.background` (at most 2 `{text, source}`) and `source_details` (`{id, title, year, page}`), empty for older reports (a pre-D165 stored report opens); `build_report` refuses background for a no-tumor report or with any place word (`claims.names_place_word`: the extractor's location claims plus every side, hemisphere, lobe, region and midline word); page and PDF show "Background from the reference library" under the Impression with a note and "Source: title, year, page N." under each sentence; `report.schema.json` and `docs/api.md` updated. Tests: backend report, PDF, schema, API, export 240 passed; frontend 302 passed |
| B4 `LlmReportWriter`: search (D161) -> frozen prompt (D162) -> local model -> one retry on invalid JSON -> the app's safety rules (D162 wording, D163 no-tumor lines, facts-card locations, background checks); fallback to the mock writer, labelled, never with the deliberate fault (D163) | Done: `app/reports/llm_writer.py` (`rag-report-1`), not yet the default (B5). The card goes to the prompt without the mask file; a search only when there is a tumor; seed 42, then 43 on an invalid reply. Kept from the model: sentences the facts card confirms (side, regions, volume within 5%; no size, midline or negated claims; no place word at all for a 2D image, a scan without orientation or a no-tumor report); missing card facts are added in the mock writer's words; the uncertain notice, the D163 no-tumor lines and "Review by a qualified specialist is required." are the app's wording; at most 2 background sentences with no place word (dropped ones logged by kind only, never text), each with its source. Fallback to the mock writer without the deliberate mistake on: model unavailable, invalid reply twice, invalid report, library missing or not matching; stored as `fallback` with `writer_details`; the page and PDF say "Written without the language model". Mock writer 2D sentence: "A tumor is detected; no outline is available for a single 2D image." Tests: `tests/test_llm_writer.py` 32 passed (fake model, synthetic passages); full backend 1420 passed, 7 skipped; frontend 303 passed, tsc and eslint clean |
| B5 Default writer = LLM writer in the worker; tests with a fake client; real-model tests marked real_llm | Done: setting `REPORT_WRITER` (`rag-report-1` default, or `mock-report-1`; anything else refused at start-up). The worker makes one writer at start (`app/reports/registry.py` `make_writer`): `LocalOllama` at `OLLAMA_HOST`, the library opened with the first report and kept (a failed open is tried again with the next report; a rebuilt library needs a worker restart). `process_report` and `run_job` now always get the writer: no hidden default. A report without the model (chat or embedding fails) or without the library is still written, with the fallback label. The opt-in live e2e test (`E2E_LIVE=1`) needs the worker started with `REPORT_WRITER=mock-report-1`, because its deliberate mistake comes only from the mock. Tests: `tests/test_report_writer_default.py` 10 passed (fake model, synthetic index written to a temporary folder); full backend 1430 passed, 7 skipped. Cloud model names (D165 point 4): commit 5634fb8, `tests/test_rag_llm.py` (`test_cloud_model_names_are_refused`, `test_settings_refuse_a_cloud_model`, `test_every_request_refuses_a_cloud_model_before_anything_is_sent`) |
| B6 The 38-card run through the app's writer: raw LLM numbers and final numbers after the app's rules, apart; time of a second worker (D163) | Run, result recorded (D167, `docs/b6_real_run.md`): B1 real-model test passed; 6 of 38 cards written by the model (5 of 5 no-tumor, 1 of 33 tumor), 32 fell back (`model_unavailable`: the 180 s limit); 0 contradicted; 2 background sentences kept. A tumor card needs about 378 s on this laptop's CPU (one diagnostic call with a 900 s limit). Owner's review: the timed run is redone on Ayesha's GPU laptop (D168, `docs/ayesha_b6_run.md`), not here. The time of a second worker was not measured |
| B6b Follow-up (D168): timeout 600 s, keep_alive 30m and warm-up at worker start, context size measured, every drop logged, background support logged as `unsupported_background`, kept sentences end with a period | Done: longest tumor prompt 3,275 tokens, `num_ctx` 4096 kept (fingerprint unchanged); quick check c01 395.7 s and c20 36.2 s, both by the model, 0 contradicted. Waits for Ayesha's run (summary.json, seconds per card, GPU memory). The moved-qualifier limit is settled in D169 |
| B6c Background qualifiers and generalising words, reply cap (D169) | Done: "qualifier_lost" (source sentence, ties included) and "overgeneralised" (opening "Typically" not counted); num_predict 400; fingerprint 52d919ef151c (prompt text unchanged). The c01 sentence is dropped against its real passage, the faithful one kept. Prompt guard: counted before sending with the model's own tokenizer (equal to Ollama's count), lowest-ranked passages left out over 3,696 tokens ("prompt_trimmed"), never sent too long; longest prompt 3,311 (c16). `real_run.py` stops unless the library has 614 chunks. Ayesha's GPU run (D167 addendum): 38/38 by the model, 0 fallback, median 25 s, i7-12650H + RTX 3050 Ti 4 GB, 58% CPU / 42% GPU, 2.8/4 GB VRAM |
| B6d Rules after the review of her reports (D170): uncertain wording, two-way match, refers-back, subset words, place words, "pituitary tumor", 2D volume and duplicates; `recheck_replies.py` | Done in code and tests; checked on the 6 model-written CPU-run replies. Her rerun with this code (D167 addendum 2): 38/38 by the model, 0 fallback, median 25.4 s, slowest 84.6 s, 0 trimmed, 16 background kept, 0 contradicted |
| B6e Subject rule ("subject_mismatch", "redefinition"), "them/their/it/its" refer back, "It"/"This" after a dropped sentence becomes "The tumor" (D171-RAG); re-check replays the run's own passages | Done: re-check of her 38 replies: 6 change (pituitary sentence out of c13, c29, c31, c32; HGG sentence out of c16; c26 "It is located ..." -> "The tumor is located ..."), background 16 -> 11, 0 contradicted, 0 fallback. PR opened for review |

Questions for Part B (asked 2026-12-23, answered in D165: all three approved, with extra rules there):
- Q1 Background and sources in the stored report. D106's format has no background, and sources are bare chunk ids;
  D164 says a report keeps each source's title, year and page. Proposal: add `background` (at most 2 sentences, each
  citing one of its sources) and `source_details` ({id, title, year, page}) to the report, empty for older reports;
  shown as a separate "Background from the reference library" part under the Impression, with the sources listed.
  Background sentences are general (no side or region may appear, D161) and get no location status.
- Q2 How a fallback report is labelled. Proposal: the stored report records `fallback` with a fixed reason code
  (model unavailable, timeout, invalid reply); the page and PDF say "Written with fixed sentences because the local
  language model was not available."; the model name stays the mock writer's.
- Q3 The library index in the app. Proposal: `build_index.py` also writes the chunk vectors to one file next to
  `chunks.jsonl`, and the app ranks by exact cosine similarity in numpy, so the backend needs no ChromaDB. Checked
  read-only on the 614-chunk index (vectors read from ChromaDB, 2026-12-23): in all 31 searches (the 3 card searches
  and the 28 questions) exact cosine gives the same top 4 as ChromaDB and the same 20 vector candidates in the same
  order, so the rated lists (A7) would not change.

Open questions (Part A):
- None. The D164 question (keep the junk filter?) is answered: keep it, also drop captions, rate the new passages.

Notes for the rater and the score (A7):
- As in A2, the card rows' `search`, `item` and `query` columns name v1/v2 and must be hidden from the rater.
- v2 is now exactly the app's search: an uncertain card gets the same 4 passages as a certain one, and a no-tumor
  card gets none (no rows). So the v2 "all 38" line covers the 33 tumor cards, the same as its tumor-only line; the
  decision line is tumor-only, as in D161.
- `retrieval_card_map.json` now belongs to this rating file (keys `v1|<type>`, `v2|<type>`); the A2 map that goes with
  `retrieval_rated.csv` is in git history (commit 26ed781).
- 2026-12-23 (owner): `retrieval_for_rating.csv`, `retrieval_rated*.csv` and `retrieval_card_map.json` are git-ignored
  and kept locally only; `retrieval_rated.csv` and `retrieval_card_map.json` were untracked. Earlier versions stay in git
  history; the owner approved a rewrite of this branch: done (D166), the files appear in no commit since `main`.

Notes:
- The rated file is tab-separated; the scorer now reads tabs or commas and prints the tumor-only lines (D161).
- ChromaDB is no longer used (B2, D165), so its telemetry setting is gone too. The old `ml/rag/chroma_db/` folder
  (git-ignored) can be deleted by the owner.
- Test hang (2026-12-23): a backend run hung for over an hour because Docker Desktop lost its containers, images and
  volumes mid-run (cause outside the repo; the local dev database is gone) and the test fixture connected with no
  timeout. Fixed: `make_engine` has a 10 s connect timeout, the fixture stops the run with one line when PostgreSQL
  does not answer, pytest-timeout gives every test 120 s, and a `real_llm` marker skips real-model tests unless
  RUN_REAL_LLM=1. After `docker compose up -d`: 1291 passed, 6 skipped in 11 min on this laptop (no test over 44 s).
  The 10 s connect timeout, the 120 s test limit and the "PostgreSQL does not answer" stop stay (owner, 2026-12-23).
- Postgres password rotated (owner's request, 2026-12-23): a new random password (`secrets.token_urlsafe(32)`) written
  into `.env` for `POSTGRES_PASSWORD` and the password part of `DATABASE_URL`, never printed; then
  `docker compose down -v` (the dev database was empty; the Redis and Caddy volumes went too, Caddy's certificates
  come from `certs/`), `docker compose up -d`, `uv run alembic upgrade head` (at 0008). The app connects.
- Found while rotating: the `alembic heads` / `alembic history` crash (fixed on 2026-12-26, D225).
- B1 real-model test (2026-12-23): `RUN_REAL_LLM=1 pytest tests/test_rag_llm.py -k real` failed on this laptop because
  Ollama could not load llama3.1:8b: "unable to allocate CPU_REPACK buffer" of 3.4 GB with 3.1 GB of 15.8 GB free.
  The embedding call passed; the client turned the chat's HTTP 500 into "the local model replied with HTTP 500"
  (LlmUnavailableError), which is what the D163 fallback catches. Run it again with more free memory (close other
  programs or stop Docker Desktop for the run).
- OS-level block for the report worker: not done, owner's decision (D165): the in-code guard is enough. Kept as a
  note only. In an administrator
  PowerShell, block outbound traffic to every address except loopback for the Python that runs the worker:
  `New-NetFirewallRule -DisplayName "NeuroScanAI worker: local only" -Direction Outbound -Action Block
  -Program "<python.exe>" -RemoteAddress 0.0.0.0-126.255.255.255,128.0.0.0-255.255.255.255,::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff`.
  Caveat: a uv or venv `python.exe` on Windows starts the base interpreter, so the rule must name the base
  interpreter, and then it applies to every Python program run with it. A separate Python install for the worker
  avoids that. Remove with `Remove-NetFirewallRule -DisplayName "NeuroScanAI worker: local only"`.
- `ml/rag/.venv` also needs SQLAlchemy and pydantic now (in `requirements.txt`): the shared code imports the app's region
  list from `app/inference/contract.py`. The backend gained `rank-bm25`; ChromaDB was dropped in B2 (D165) and left
  `ml/rag/requirements.txt`.
- Junk filter proposal (A4), per paragraph block before chunking, so useful text beside junk stays: 1120 blocks
  (22,446 words, about 7% of the library) dropped: reference entries 472, title and affiliation lines 254, table
  fragments 244, licence and declaration text 150. Chunks 728 -> 668. Rated-useful passages (27 rated 2) keep 96% of
  their text on average; what goes from them is page headers and affiliation lines.

## Phase 3 - the 3D models in the app

Step 5: put the trained 3D models into the app. Goal in simple words: a 3D study is two files of the same patient,
T1C and T2. The segmentation model outlines the tumor core and the swelling around it (edema), the app measures both
volumes and finds side and regions on the SRI24 map, then the 3D classifier names the tumor type from a cube around the
outline. The result page shows both sequences with the outline. Branch `phase3-3d`, from `phase3-rag-integration`
(rebased on `main` after the RAG pull request is merged). Decisions D171 onwards. The RAG code is not changed.

If this was compacted or started fresh: read this section, D171 onwards and `git log`, continue from the next open step.

Agreed answers (owner, 2026-12-24): see D171.

| Step | State |
|---|---|
| 1 Branch, packages (D172), manifest and checked loading (D173), CPU timing on one case | Done: `b6c5617`. Owner's answers and the two added scripts: D176 |
| 2 3D study upload: T1C + T2, matching and same-space checks, refusals, migration 0009 (progress step) | Done: `cba7e83` (D177) |
| 3 Worker: segmentation, volumes, regions, crop, classifier, GPU/CPU, progress messages; "tumor core volume" wording | Done: `7e95fc4` (D178), not pushed. Reviewed by the owner |
| 4 Results page: T1C/T2 viewer, core and edema overlay, volumes, progress; top class and runner-up with confidence (D175); screenshots for the design review | Done (D179), not pushed; waiting for the owner's design review |
| 5 CI tests with synthetic volumes; local check on six cases (3 fold-0 validation, 3 locked test); 3D gate trial; docs | Done: `3646233` (D180 to D183), reviewed by the owner; answers: D184 |

Step 1 notes:
- Settings `SEG3D_MODEL_DIR`, `CLS3D_MODEL_DIR` (in `.env.example`, empty). After pulling: `uv sync` in `backend/`, set
  both in `.env` (examples in `.env.example`).
- Timing (D174, one BraTS case, CPU, 4 threads): 1 fold no mirroring 94 s; 2 folds no mirroring 183 s; 2 folds
  left-right mirroring 355 s; 2 folds mirroring on 3 axes (validation setting) 1474 s (24.6 min). Peak memory 3.6 GB.
  All four agree closely (Dice against the full setting 0.979 to 0.992 whole tumor, 0.994 to 0.997 core).
- Found on the way: timm goes back to 1.0.22 (nnunetv2's requirement, D172), with identical 2D model outputs.
- Answered by the owner (D176): CPU setting B, GPU setting A; `cls3d_train_tumoronly.py` and `prep3d_kaggle.py` added.
  Still open: the tumor-only results file lacks the tumor-only text (D176 point 2); is the pituitary T1 contrast-enhanced
  (D176 point 3); `cases.csv` for the duplicate pituitary pairs (D176 point 4); the 3D test cases for `D:\testdata\3d`.
- Earlier questions (step 1 report, now answered): the committed `cls3d_train.py` matches the earlier `cls3d` run, not
  `cls3d_tumoronly` (no tumor-only masking in it; the two results files differ); the duplicate pituitary scans that
  nnU-Net excludes are not excluded in `cls3d_train.py`; the patient-level split cannot be checked without the prep3d
  script.

Step 2 notes (D177):
- Endpoints `POST /scans/studies` (T1C) and `PUT /scans/{id}/sequences/t2` (T2); docs/api.md. A single 3D upload is
  now refused (`needs_t2`). After pulling: `uv run alembic upgrade head` (migration 0009), `npm run build` before the
  browser tests.
- Tests: backend 1579 passed, 9 skipped (real-model and Linux-only tests, as before); frontend 308 unit tests and
  68 browser tests passed. The frontend unit tests were run with `--maxWorkers=1`: with several workers vitest 5.1.2
  failed to start some test files on this laptop ("failed to find the runner"), on files changed and unchanged
  alike; one worker passes everything. Worth watching in CI.
- Weak spot told to the owner: only co-registered T1C + T2 pass the same-grid check (BraTS-preprocessed NIfTI works;
  raw scanner series usually do not). Resampling DICOM series that share a frame of reference is listed for later.
- For step 3: the analyzer still gets the T1C only (`CleanedStudy.t1c`); the T2 is in `CleanedStudy.t2_voxels`.
  `scans.progress_step` exists and is unused. nnU-Net and the classifier must not run in the parsing child (no torch
  next to an untrusted file, D152); the plan is the worker's inference process, as for 2D.

Merge of `main` (PR #23, RAG) into `phase3-3d` (`e70a4ea`, 2026-12-24): merged, not rebased; one conflict in
`docs/decisions.md`, both kept (the RAG D167 addendum 2 and D171-RAG first, then the 3D D171 to D177), nothing
renumbered. Full backend suite after the merge: 1602 passed, 9 skipped.

Step 3 notes (D178):
- The worker starts a second inference process for 3D studies on the first study (`Study3dService`); the parsing
  child sends the clean voxels. Needs `SEG3D_MODEL_DIR` and `CLS3D_MODEL_DIR` in `.env`; without them a 3D study fails
  with `model_unavailable` (no mock fallback).
- New: `app/inference/real3d/postprocess.py`, `classifier_input.py`, `predict.py`; `app/worker/inference3d_protocol.py`,
  `inference3d_server.py`; `ml/evaluation/seg3d/run_case.py` (one case end to end, with Dice when a label is given).
- The report says "The tumor core volume is X ml." (written by the app); the RAG prompt fingerprint is unchanged.
- The page shows the progress text, the segmentation setting (and the GPU-out-of-memory note), both volumes and why a
  result has no location (not on the atlas grid). The full results page is step 4.
- Real-model check on one BraTS case: see D178 (Dice 0.942 whole tumor, 0.979 core, glioma 0.9949).
- Step 3 review (D178): full backend suite again, 1675 passed, 9 skipped. Pituitary T1 is contrast-enhanced (paper). GLI_00000_000
  is a locked test case, so its Dice is an unseen result. PIT_124 (test) = PIT_125 (trainval) is split, without effect on
  the published test figure; PIT_2 = PIT_87 are both trainval.

Step 4 notes (D179):
- Viewer: T1C / T2, tumor core and edema with a legend and a switch each, Play / Pause. Facts: classification line, both volumes.
- New endpoint `GET /scans/{id}/image/t2`; `analyzer.classes` and `calibrated`; technical details in the audit log
  (`scan.finished`) and the export (`technical_details`), no longer on the page.
- Tests: backend 1681 passed, 9 skipped (real-model, real-LLM and Linux-only tests, as before); frontend 321 unit and 70 browser
  tests passed. Not run yet: a real scan through the real models and this page together (step 5).
- Screenshots: `docs/screenshots/analysis-result-3d-study*.png`, `analysis-waiting-3d-study*.png` (synthetic head).

Step 5 notes (D180 to D183):
- The 3D classifier is calibrated (T = 0.7584). `CLS3D_MODEL_DIR` must now also hold `calibration_cls3d.json`; without it the
  3D models are unavailable. After pulling: `uv run alembic upgrade head` (migration 0010) and `npm run build`.
- A 3D study with an empty or missing T2 is analysed with a warning; "This examination has no T2" on the upload page
  (the checkbox was removed later, D193; the API keeps it).
- No image gate for 3D: the 2D gatekeeper refused a real glioma. The upload page said the app cannot check for a brain (until D193).
- A `.nii.gz` that unpacks to at most 128 MB may pass the zip-bomb ratio (an all-zero T2 needs it).
- Six real cases (table in D182), a functional check and not an evaluation: type right in 5 of 6. MEN_01431_000 is called glioma at 0.793, not marked uncertain;
  PIT_101 has an outline of the right size mostly in the wrong place (Dice 0.335).
- Tests: backend 1714 passed, 9 skipped (real-model, real-LLM and Linux-only tests, as before; run as two halves, each on its own
  test database); frontend 326 unit and 71 browser tests passed. Do not run the suites together on this laptop: test
  processes crashed under the load, and the unit tests had to be run again.
- Not done: a real study through the browser, worker and page together; the cases ran through the same cleaning and
  analysis code, but without upload, database or page.

After the step 5 review (D184):
- Without a usable T2: no side, no regions, always "Uncertain"; the volumes stay. The T2 warning is in the report and its PDF.
- Known weak spots of the 3D models: PIT_101 (outline mostly in the wrong place, right volume) and MEN_01431_000 (wrong type at 0.793, so
  not marked uncertain). Nothing on the page can tell the user about either.
- **Planned: a larger evaluation on the locked test set, on a GPU** (end to end: nnU-Net's outline, then the classifier). Only that gives
  figures that may be quoted; it also measures the calibration with nnU-Net's outlines (D180).
- Tests: backend 1727 passed, 9 skipped (as before); frontend 326 unit and 71 browser tests passed.
- Screenshots: `docs/screenshots/analysis-result-3d-study-no-t2-light.png` and `-dark.png` (synthetic head).

## M-2D — real 2D pipeline: outline, crop classifier, cross-check (started 2026-12-25)

Branch `phase3-2d`. Plan approved by the owner on 2026-12-25; decisions from D185. In simple words: detect, then locate, then name.
gate2 (brain MRI?) and a skull check -> cls4 (tumor or not, nothing else) -> seg2d (the outline) -> cls2d_crop (the type, from the
tumor only) -> a cross-check of cls4 against the outline.

Steps, each committed and pushed:
1. [x] Models: manifest, loading, settings (`SEG2D_MODEL_PATH`, `CLS2D_CROP_MODEL_DIR`), `segmentation-models-pytorch==0.6.0`.
2. [x] Pipeline (`real2d/`): `segment.py`, `crop.py`, `skull_check.py`, `presence.py`, `predict.py`; label `cannot_determine` in the contract.
3. [x] Worker: mask back from the inference process, stored encrypted; rejection `skull_stripped`; audit log.
4. [x] API, report writers, PDF: outline area, reasons, no cls4 guess in the API, local time.
5. [x] Pages: outline on 2D images, reasons, skull-stripped page, no model names or scores, simulated-check banner.
6. [x] Real-model check `ml/evaluation/seg2d/run_cases.py` (8 images and 3 skull-stripped slices), docs, full test run.
7. [x] When the two checks disagree, that is the headline, without a type or a percentage (D191); the viewer writes its zoom as "1×".
8. [x] 2D takes one PNG or JPEG only; DICOM and NIfTI go under 3D study (D192).
9. [x] Upload page: requirements only, T2 required (D193); a case folder fills both boxes by file name (D194). Tried in the browser with
   the six cases of `D:\testdata\3d\`: the right two files each time, never the outline.

Result: the pipeline runs in the app. In the real-model check (D189) all six tumor images got the right type, one of the two images
without a tumor was marked uncertain with a wrong tumor type, and the three skull-stripped slices were refused.

Open:
- The real report checker (CGVM) still has to replace the mock; until then every result and report carries the "simulated" banner.
- The 2D models have been tried in the app on 8 images only. A run over the locked test images through the app is still to do.
- Single DICOM slices are no longer taken as 2D (D192). To bring them back, first test the 2D models on real ones.

## Phase 3 - the real report checker switched on (Block A, plan of 2026-12-25)

Branch `phase3-cgvm-on`, from `main` at `d459abd` (PR #27 merged). Decisions from D197. **State: "go" on 2026-12-25, all four suggested answers accepted.**

In simple words: until now a stand-in compared each report sentence with the facts card. From now on `cgvm-1` measures the stored tumor
outline itself and compares each sentence with that. Sentences that do not match, or cannot be checked, are highlighted with a short reason.

If this was started fresh: read this section, D137 to D149, D184, D195 onwards and `git log`, continue from the next open step.

### Numbers used

| Rule | Value | Today in `thresholds.py` |
|---|---|---|
| Measured part for side, region, size, midline | tumor core; the whole tumor if the core is under 1 mL | same |
| Volume accepted within | 10% or **1.0 mL**, the larger | 10% or 2.0 mL |
| Size accepted | axial to 3D diameter, 5 mm wider at each end | same |
| Region involved | at least 10% of the tumor or 1 mL | same |
| Region not involved | under 1% in it and at least **3 mm** away | 5 mm |
| Left or right / bilateral / midline | at least 90% / 1 mL each side / 50% in midline structures | same |

The two bold values are the chosen setting of D148. The published result (863 of 893 caught, 2 of 639 wrongly flagged) belongs to that setting;
the app still has the defaults (851 of 893). They change now, so that the app runs what was evaluated. The facts card does not change: neither
value decides its side, its regions or its volume.

### Found while planning

1. **Core under 1 mL: a correct volume would be marked wrong.** The report gives the core volume (0.8 mL), the checker then measures the whole
   tumor (12.5 mL) and says "contradicted" (tried with a made-up mask). The evaluation never met this: its smallest core was 1.39 mL.
   Plan: a volume is always compared with the core volume the report states; side, region and size keep the 1 mL fallback. Without any core
   voxels, the whole tumor is used.
2. **Outside the atlas grid the checker gives up on everything**, volume and size too (D144 rule 6). Plan: measure volume and size without the atlas.
3. **The checker is not told that the T2 is missing.** It would measure a side on an outline that may be in the wrong place. Plan: the worker
   passes the reason along with the mask (no T2, no orientation, 2D).
4. **Few highlights on finished reports.** The writer already removes places and volumes that do not match the facts card, and the facts card
   comes from the same outline. A finished report without a known location may not name one at all. So red and grey will be rare there,
   and "A 2D image has no known orientation" appears almost only in the check of the raw draft. The raw draft is where the checker's work shows.
5. **"Verified" means "matches the outline", not "correct".** If the outline is wrong (PIT_101, D182), a sentence can match a wrong outline.
   The note under every report keeps saying so.

### Steps (each: tests, commit, push)

0. [x] Commit what the last session left uncommitted: D195 (user name for the model processes), D196 (the report model leaves memory before a
   3D study), their tests, and 49 redrawn screenshots.
1. [x] **Checker rules.** (D197 to D199) `cgvm/thresholds.py` (the two values), `cgvm/mask_facts.py` (volume and diameters without the atlas; core volume kept
   beside the measured part), `cgvm/checker.py` (points 1 to 3; short reasons), `reports/interfaces.py` (why a place cannot be checked).
   `ml/evaluation/cgvm/eval_cgvm.py` keeps the old values as its "defaults", so its results stay reproducible.
2. [x] **Switch.** `reports/registry.py`: `DEFAULT_CHECKER = "cgvm-1"`. `worker/report_job.py`: mask decrypted in memory only, passed with the
   reason. 2D: side and region "Cannot verify", "A single 2D image has no known orientation"; no volume on 2D; the 2D mask is never opened.
   No claims, no tumor, unreadable mask: a finished report, never a crash.
3. [x] **Raw draft.** (D200) `reports/contract.py`, `llm_writer.py`, `build.py`: inside the encrypted report file, optional so older reports still open:
   the model's sentences as written, each removed sentence with its reason, each reworded one, and `cgvm-1`'s check of every raw findings and
   impression sentence. Raw background is kept but not checked (general knowledge). Also kept when the report fell back after an unusable
   reply. Never in the logs, never in the page's API answer. No database change.
4. [x] **Wording.** (D201) New `reports/wording.py`, used by the API, so page and PDF show the same text:

   | Claim | Matches | Does not match |
   |---|---|---|
   | Side, region | Location verified | Location contradicted |
   | Volume | Matches the measured volume | Does not match the measured volume (measured X mL) |
   | Size | Matches the measured size | Does not match the measured size (measured X mm) |
   | Midline crossing | Matches the outline | Contradicted by the outline |

   "Cannot verify" for all kinds. With several claims in a sentence the worst decides (D115), and its kind gives the words. Reasons such as
   "The outline is mostly in the left hemisphere (97%)."
5. [x] **Page and PDF.** (D202, D203) `report-document.tsx`, `lib/api/scans.ts`, `reports/pdf.py`, `schemas/reports.py`: red and grey sentences highlighted with
   label and reason; verified ones plain with a small green check mark and label; no claim: a dash. No model names. Reports checked by
   `mock-check-1` are not checked again, keep the "simulated" banner and say "Checked by the earlier test checker". New reports and result pages
   have no banner. `docs/DESIGN.md`, `docs/api.md`, `CLAUDE.md` and new screenshots.
6. [x] **Evaluation.** (D204; both modes run on 2 cases here, the full run waits for the GPU laptop) `ml/evaluation/cgvm/eval_raw_drafts.py` (default: the six cases of `D:\testdata\3d\`), table as CSV and Markdown, and
   `docs/eval_raw_drafts.md` for the GPU laptop. Run on 1 or 2 cases here. It has its own time limit for the language model: at the app's limit
   most reports on this laptop fell back to fixed sentences (32 of 38, D167). Raw texts stay in a git-ignored folder; only numbers are committed.
7. [x] All suites, docs, last push. No pull request, no merge. Backend 1872 passed, 9 skipped (real models, real LLM); frontend unit tests, types and
   build clean; browser tests 82 passed and 27 screenshot tests passed (after step 5, no frontend change since).

Tests in CI use small made-up masks: tumor on one side, both sides, midline, wrong grid, missing T2, 2D, no claims, wrong volume, core under
1 mL, older mock report, raw draft that breaks the report format. Real models and the language model run locally only.

### How the totals are counted

"The model made N wrong location or volume claims in its drafts; the writer removed A, CGVM flagged B":
- N: raw claims that `cgvm-1` marks as contradicted. A: those in sentences the writer removed. B: those still in the final report and flagged there.
- Counted apart: raw claims that cannot be verified (for example an invented side on a scan outside the atlas grid), and correct sentences removed
  for other reasons (the writer always replaces the model's volume sentence with its own).
- Limits to state in the thesis: "wrong" means "does not match the app's own outline". Six cases are few: the two pituitary scans are outside the
  atlas grid and MEN_01431_000 has no clear side, so only three can show a wrong side. N may be 0.

### Questions for the owner (the plan uses the suggested answer unless told otherwise)

1. The two values of D148 for the app: yes (suggested).
2. Volume compared with the core also when the core is under 1 mL (point 1): yes (suggested). It differs from "exactly as evaluated", for a case
   the evaluation did not contain.
3. Verified sentences without the evidence line and the claim list under them: yes (suggested). This changes D117 ("always shown") for verified
   sentences only; the evidence stays stored.
4. The raw draft in "Export my data": yes, as `report_draft.json` with a note that it is unchecked model output (suggested), because the export
   promises the user everything stored about their scans.

## Phase 3 - realistic report layout, patient details kept apart from the AI (Block B, plan of 2026-12-25)

Branch `phase3-report-b`, from `main` at `4706f9e` (PR #28 merged). Decisions from D205. **State: "go" on 2026-12-25, all four suggested answers accepted. All 7 steps done; not merged.**

In simple words: the report gets the sections of a real radiology report. The clinician can add who the patient is. Those details are kept
in their own encrypted table, no AI step ever gets them, and they are put into the report only when it is shown or downloaded.

If this was started fresh: read this section, SECURITY.md, D51, D106, D165, D190, D200 to D203, D205 onwards and `git log`, then continue from the next open step.

### What changes in the contracts

| Contract | Change |
|---|---|
| Facts card, report writer's format, stored report file, prompt (`52d919ef151c`) | none |
| Database | migration 0011: new table `patient_details`; no existing table changes. Its downgrade drops the table, so the details in it are lost |
| `GET /scans/{id}/report` | new `document`: header, examination, technique, indication, limitations and the lines of findings and impression, ready to show. `clinical_information`, `background_title` and `background_note` go. `report` and `checks` stay, background and sources included |
| New: `GET`, `PUT`, `DELETE /scans/{id}/patient-details` | JSON, own scans only (otherwise 404), CSRF, rate limit |
| `GET /scans` | see question 3 |

### Found while planning

1. **The exam date is not known today.** The header asks for it, but the list of form fields does not have it, and the app removes dates from DICOM
   files. The upload date is not the exam date and must not stand in for it. See question 1.
2. **The fixed last line would say the same thing twice.** Reports already end with "Review by a qualified specialist is required." (or "Specialist
   review is required." / "Specialist review required."), written by the app. See question 2.
3. **Pre-filling happens in the browser.** The form is filled in before anything is sent, so the page itself reads the DICOM tags of the first slice (also
   inside a .zip). No unconfirmed detail reaches the server's database. NIfTI, PNG and JPEG have no such tags: nothing is pre-filled there.
4. **Another file must not keep the last patient's details.** Choosing another T1C or case folder, or switching between 2D and 3D, clears every
   pre-filled value. Values the clinician typed or changed stay, with a note to check them.
5. **What "the AI never sees it" does not cover.** The uploaded DICOM file itself still holds its tags until it is processed (encrypted, then deleted), and
   the sandboxed file reader compares the patient ID of T1C and T2 in memory (D177). That is as today, and no model gets it. SECURITY.md will say so.
6. **FastAPI's own error reply repeats what was typed.** A refused form would send the values back in the error text. The new endpoint gets its
   own reply that names the field only.
7. **The PDF font has no Urdu or Arabic letters.** A name in Urdu would print as codes such as `[U+0627]`. See question 4.
8. **The privacy notice says patient details are removed.** That stays true for the scan file, but the notice must now also say that details typed in the form are stored.

### The report, in this order (page and PDF from the same `document`)

| Section | Text |
|---|---|
| Header | Patient name, Patient ID, Age, Sex, Referring doctor, Exam date (question 1), Report date in local time. Missing: "Not recorded" |
| Notices | as now (uncertain, checks disagree, T2 warning, contradicted, fallback, test model), between header and Examination. The grey 2D / orientation notice moves to Limitations |
| Examination | "MRI brain, single 2D image" / "MRI brain, 3D: post-contrast T1 (T1C) and T2" / "MRI brain, 3D: post-contrast T1 (T1C)" without a T2. Older 3D uploads of one file: "MRI brain, 3D", sequence "Not recorded" |
| Technique | 2D: one image was analysed; its sequence is not recorded. 3D: both sequences were analysed together, as labelled at upload. T2 missing or empty: says so |
| Clinical indication | the clinician's text, else "Not provided" |
| Findings, Impression | sentences, statuses, highlights and reasons exactly as now; then the fixed last line, without a status |
| Limitations | 2D: "Side and region cannot be determined from a single 2D image." No usable T2: the existing T2 warning. 3D file without orientation: the existing orientation notice. Always: "This is an AI-generated draft for decision support." |
| Disclaimer | as now; in the PDF also at the foot of every page |

The note about the green mark stays under Impression. Background and sources are no longer shown, but stay in the stored report, the API's `report` and the export.

### Patient details

- **Fields**, all optional: name, patient ID, age (whole years, 0 to 130), sex (Female, Male, Other), referring doctor, clinical indication (up to 500 characters),
  exam date (question 1). Plain text on one line, no control characters. A date of birth is never stored: only the age taken from it.
- **Table** `patient_details`: `scan_id` (unique, deleted with the scan), `owner_id`, `wrapped_key`, `sealed`, times. All fields are one AES-256-GCM value with
  its own random data key, wrapped by the master key and bound to the row, as for scan files (D52). A new key at every change.
- **Way in**: sent on their own right after the scan is accepted, never with the file. If that fails, the page says so and offers "Try again" or "Continue without".
- **Change later**: "Edit patient details" on the report page. Nothing is written again: the next view and PDF show the new values.
- **Shown** only in the report header and Clinical indication, the PDF, and the list of question 3. Not on the result page, in the PDF's file name or in its properties.
- **Audit**: `patient.details_added`, `_viewed`, `_changed`, `_deleted`, with scan id and field names, never values. Deleting a scan or the account records it too.
- **Export**: `patient_details.json` in the scan's folder, labelled as identifying a person; the PDF there has the header. README updated.

### Steps (each: tests, commit, push)

1. [x] **Report layout, backend.** (D205, D206) New `reports/layout.py` (all app-written sections, one place for page and PDF), `schemas/reports.py`, `reports/pdf.py`,
   `docs/api.md`. Tests: order of sections, 2D / 3D / no T2 / older texts, limitations only when they apply, background and sources stored but not shown.
2. [x] **Report layout, page.** `report-document.tsx`, `lib/api/scans.ts`, fake API and tests. `docs/DESIGN.md` (sections of the report).
3. [x] **Patient details, storage and API.** `models/patient_details.py`, migration 0011, `services/patient_details.py`, `schemas/patient_details.py`,
   `api/patient_details.py`, `core/permissions.py`, `services/audit.py`. Tests: encrypted at rest, 404 for others, audit without values, errors without values.
4. [x] **Into the report, export and deletion.** `services/reports.py`, `reports/layout.py`, `services/data_export.py`, `services/scans.py`,
   `services/account_deletion.py`, and `services/scan_list.py` for question 3.
5. [x] **Proof that no AI step gets them.** A scan with made-up details goes through the whole worker with fakes: the values are not in the facts card, the
   model inputs, the language model's request, the raw draft, the stored report or the logs, and the worker never queries `patient_details`.
6. [x] **Form and pre-fill.** New `patient-fields.tsx`, `lib/upload/dicom-tags.ts` (reads only the tags needed), `upload-form.tsx`, `study-upload.tsx`,
   the edit dialog on the report page, the History column, the privacy notice. Tests with made-up DICOM files ("Test Patient 001").
7. [x] **Documents and full check.** SECURITY.md, `docs/decisions.md`, `CLAUDE.md` (one line), two light screenshots (report page, first PDF page), all suites, push.
   No pull request, no merge. No real model or language model runs on this laptop.

### Questions for the owner (the plan uses the suggested answer unless told otherwise)

1. **Exam date:** add it as a seventh optional field, pre-filled from the DICOM study date, stored encrypted with the others; else "Not recorded". Suggested: yes.
2. **Last line of the impression:** show only "Specialist review recommended." and leave out the app's older closing sentence, which stays in the stored report.
   It is softer than "required", but the disclaimer on every page still says "required". The amber "Checks disagree" headline keeps its words (D191). Suggested: yes.
3. **Lists:** History gets a Patient ID column (no name); the Dashboard shows neither, because it is the page most often open on a shared screen. Loading
   History then writes one "viewed" audit entry per page of the list, if it shows any patient ID. Suggested: yes.
4. **Letters:** the form takes only letters the PDF can print (Latin with accents, Greek, Cyrillic) and says so, instead of printing codes. Urdu needs another font
   and right-to-left text, as a later improvement. Suggested: yes.

## Phase 3 - Report trail, review and approval (Block C, 2026-12-25)

Built on branch `phase3-report-c`, no pull request yet. Decisions D211 to D216.

1. [x] **Flaky browser test** `upload.spec.ts` fixed: the fake scan stays queued, so its results page no longer asks for an image that is not there (D216).
2. [x] **Report trail**: excerpts of the reference passages are stored with each new report; `GET /scans/{id}/report/trail`; the tab with six steps and the
   evidence slice.
3. [x] **Review and approval**: migration 0012, edits with a second check and warnings, approval line on page and PDF, audit, export, `review-stats`.
4. [x] **Uncertain results**: best guess and runner-up also on the report page and the PDF.
5. [ ] **On the GPU laptop** (needs the real models and the language model): one real 3D and one real 2D report. Look at the trail: passages with excerpts, the
   first draft, the filter, and the evidence slice of a real location sentence. Reports written before this block show "Not recorded" for the passages.

Before using it: `uv run alembic upgrade head` (0011 and 0012), then restart the API and the worker. The demo account needs the clinician role:
`uv run python -m app.cli set-role --email <address> --role clinician`.

Numbers for the thesis: `uv run python -m app.cli review-stats`.

## Phase 3 - 3D tumor model (Block D, 2026-12-25)

Built on branch `phase3-3d-model`, no pull request yet. Decision D217.

1. [x] **Surfaces in the worker**: `app/services/mesh.py`, migration 0013, encrypted, `GET /scans/{id}/mesh`, `build-meshes` for older scans.
2. [x] **3D view** beside the slices for 3D results with a tumor: turn, zoom, reset, keyboard, letters, legend, head or brain outline (off at first).
3. [ ] **On Ayesha's laptop** (needs real scans; the demo bundle has 6 real 3D cases):
   - `uv run alembic upgrade head`, then `uv run python -m app.cli build-meshes`; note the size and time of each case.
   - The tumor is on the same side in the 3D view and in the axial slices, for each case.
   - "Show brain outline" looks like a brain, without holes or loose pieces; the core shows through the edema.
   - Turning is smooth; a small tumor and one with several pieces look right.
   - One case analysed from the start gets its 3D view without `build-meshes`.

Before using it: `uv sync`, `uv run alembic upgrade head` (0013), `npm ci`, then restart the API, the worker and the frontend.

## M7 finished (2026-12-25)

Built on branch `m7-finish`, no pull request yet. Decisions D218 to D222.

1. [x] **Report trail page** in the sidebar for clinicians: live steps while an analysis or a report runs, then the full trail.
2. [x] **Research page** `/research` in place of Benchmarks, for researchers and admins; the server refuses clinicians.
3. [x] **Results of the current models** with a model card each (`docs/benchmarks/current_models.json`); the Phase 1 file is deleted.
4. [x] **Processing record**: time per step, processor and model checksums, in the audit log and the export only.
5. [x] **Audit log**: every event has a plain line and a filter group; the 3D model's events are new.
6. [x] **Delete and export**: one test with a scan that has everything (`backend/tests/test_whole_scan_deletion.py`).
7. [x] **Old text**: README, `ml/README.md`, `CLAUDE.md`, API notes, dashboard notice.

Before using it: `uv run alembic upgrade head` (0014), then restart the API, the worker and the frontend.
Next: M8 (security testing, performance, documentation).

## Owner's changes: approval, DICOM, series (2026-12-26)

Built on branch `fixes-approval-dicom-series`, on main since pull request #34. Decisions D223 to D227.

1. [x] **Patient rows** always in the report header, "Not provided" in grey; approval needs the name and the ID, checked on the server.
2. [x] **`alembic heads` and `alembic history`** work again.
3. [x] **Compressed DICOM**: JPEG, JPEG lossless, JPEG-LS and JPEG 2000.
4. [x] **Series picker** for an upload with several series; the others are deleted with the choice.

Tested with made-up files only. Before the open house, try one real compressed series and one hospital CD, on this computer and never in the repository.
Before using it: `uv sync`, `uv run alembic upgrade head` (0015), then restart the API, the worker and the frontend.

## New look and easier flow (2026-12-27, branch `ui-navy-flow`)

In simple words: the app looks calmer and each page has one clear next step. Nothing was removed; decisions D228 and D229.
- Theme: new tokens for light and dark, navy sidebar, title and main action in the top bar, tags for tumor types.
- New analysis: one page with a step bar and a pinned "Analyse scan" bar. Then live steps, the report by itself, and the result.
- Moved: Research to the bottom of the sidebar; report links from the dashboard rows to History only; "New analysis" and "Delete scan" to the bottom of the result page.
- New tests: contrast of all colour pairs in both modes, one primary button per page, nothing sent before "Analyse scan", the automatic report (done, refused, failed, reload,
  "View result now").
- Backend, API, PDF and security headers: unchanged.

## New shell, part 1 (2026-12-27, branch `ui/new-shell`)

In simple words: new colours and shapes on every page, and a menu at the top instead of the side. Decision D230.
- Theme: blue accent in light, orange in dark; corners by mode; the viewer stays dark with a blue accent on a light page.
- Top menu, centred, one line for every role from 1024px; below that a button opens it. Email and role on the account button.
- New tests: menu on one line for each role, keyboard use, nothing covered by the sticky bars, every table at 1264px in both modes, contrast of the menu and the viewer.
- The pictures in `docs/screenshots` were taken again on 2026-12-28 (next section).

## New dashboard, part 2 (2026-12-27, branch `ui/dashboard`)

In simple words: the dashboard shows the latest 3D scan, who the patient is, and how many reports wait for the user. Decision D231.
1. [x] **Full name** of the account, optional: migration 0016, `PUT /auth/me/name`, Settings, Profile.
2. [x] **`GET /scans/dashboard`**: newest five, latest finished 3D scan, patient name and ID for the owner only, one audit entry per page. Two more counts in the summary.
3. [x] **The page**: turning brain, real slices on request, two-line table, the user's card, account boxes. Both modes, phone width, keyboard, reduced motion.

Before using it: `uv run alembic upgrade head` (0016), then restart the API and the frontend. `npm run dev:fake` shows it without a backend.

## New analysis, part 3 (2026-12-27, branch `ui/new-analysis`)

In simple words: the pages from choosing a file to the result have the new look. Decision D233.
- [x] New analysis with two cards and the rounded bar; Choose series; Analysis in progress with the turning brain; Scan not accepted and Analysis failed.
- [x] The owner's yes to the accent for the current step, the spinner and the upload's progress bar (D233, 2026-12-27).
- [x] Part 4: the result page (below).

## Result, report and Report trail, part 4 (2026-12-27, branch `ui/result-report`)

In simple words: the result, the report and the Report trail have the new look. Nothing in the backend or the PDF changed. Decision D234.
- [x] Result page: large tumor type, one dark blue frame for the slices and the 3D view, confidence as small bars, the report button in "Next step".
- [x] Report page: key image and "What the marks mean" beside the report.
- [x] Report trail: six numbered cards, the slice beside the opened sentence.
- [x] The owner's yes (Zukhrof, 2026-12-27) to the key image loading by itself: more "file viewed" entries in the audit log, and it counts towards 300 files an hour (D234).

## History, Settings and the pages before sign-in, part 5 (2026-12-27, branch `ui/history-settings-auth`)

In simple words: the last pages have the new look. **The redesign, parts 1 to 5, is complete.** Decision D235.
- [x] History: large title, one card with the count at its top right, taller rows.
- [x] Settings: every section on one page, with a Theme card; the older addresses lead to their card.
- [x] Sign in, Create account and the other signed-out pages: the brain and the form in one card (changed 2026-12-28); it turns on the first two. A theme choice at the top right.
- [x] Report: the usual space above a coloured first sentence.
- [x] The owner's yes (Zukhrof, 2026-12-27) to the new slogan and to the shorter sentence in the privacy notice.
- Admin and Research were looked at beside the new pages: nothing is broken. They keep the smaller title and older cards.
- The pictures in `docs/screenshots` were taken again on 2026-12-28 (next section).

## The owner's change list, part A (2026-12-28, branch `fixes-owner-ui`)

In simple words: the viewer fits in the window, the 3D view shows a clear brain, and the 2D report is short. No model, threshold or check changed. Decision D236.
- [x] Slice viewer, 2D image and 3D view follow the window; picture and sliders fit at 1366 x 768 and 1920 x 1080.
- [x] 3D view: see-through brain from the start, clear yellow edema, solid cyan core, letters beside the model.
- [x] "Edited by the clinician" only in the Report trail and the audit log.
- [x] 2D report: one note, no column of dashes, no "glioma..", PDF on one page. Approved reports keep their words.
- [x] Report trail: steps 2 to 4 are one true line when fixed sentences were used.
- [x] "1 in 125" is gone from the page of a scan that was not accepted. "Change file" has a test.
- [x] What gets the focus never stays partly under the top bar, also in Firefox (D237; the bug was there before this branch).

## AI pipeline fixes and speed (2026-12-29, branch `fixes-pipeline-speed`)

In simple words: failures say why, raw 3D scans work, a side or region is only named when it is sure, and 3D scans are faster. No model was trained again. Decisions D238 to D241.
- [x] #17, #16: every failure of a model process is in the log without patient data; memory is checked first; a report gets its memory back and one more try.
- [x] #20: new skull rule. Fresh slices: 237 of 240 stripped ones refused (145 before), 0 of 90 with skull refused (10 before). **3 are missed; the owner decides whether the limits change.**
- [x] #15: raw 3D scans get a brain mask (HD-BET and 26 mm). PIT_51 has no stray pieces any more.
- [x] #13: scans that do not lie on the atlas are aligned; what is not sure within the error is "cannot verify". MEN_00071 is a test case.
- [x] #11, #21: `INFERENCE_DEVICE`, `INFERENCE_MIRRORING`, PyTorch for NVIDIA cards as an option, models loaded at start-up when memory allows.
- [ ] **On Ayesha's laptop**: `docs/gpu_timing.md` (four runs, about half an hour). Until then the times for a graphics card are estimates.
- [ ] After her numbers: keep mirroring on a card, or turn it off.
- [ ] M9: the same setup on a rented GPU server with 24 GB (README, "3D models on an NVIDIA graphics card"); not tried yet.

Before using it: `uv sync`, install the brain mask model and add `HDBET_MODEL_DIR` to `.env` (README), then restart the API and the worker.

## Pituitary location (2026-12-29, branch `fix-pituitary-location`)

In simple words: a small tumor near the sella now gets a side and the sellar region, because the middle of the head and the sella are looked for in the scan itself. No model was trained again. Decision D242.
- [x] #32: middle of the head by symmetry, the sella aligned to the MNI head with its skull, one definition of the sellar region, six starting points so that a wrong place is not believed.
- [x] PIT_51, PIT_29 and PIT_101: "cannot verify" before, now midline and sellar region with the app's outlines. **PIT_101's outline is on the normal gland, not the tumor; with the expert's outline the side is right.**
- [x] The 4 BraTS cases with an expert outline and MEN_00071 have the same side and regions as before.
- [ ] **On Ayesha's laptop or Kaggle**: the 28 pituitary test cases (`ml/evaluation/location/README.md`).
- [ ] Nobody has marked the true sella or middle in any scan, so the error against the truth is not known. Ten scans marked by a radiologist would settle it.

## The owner's change list, part C (2026-12-29, branch `fixes-owner-final`)

In simple words: small fixes on the dashboard and in Settings, a profile photo, clear reasons for refused zips, drafts that say so, and a first check that a 3D scan shows a brain. No model was trained again.
Decisions D243 to D249, migrations 0017 and 0018.
- [x] A, C, E: "Change password" in Settings sends the reset email; no password tile and no referring doctor on the dashboard; step numbers of the trail are read once (D243).
- [x] F: a refused zip names its one real reason, also "several cases" for a DICOM zip of several patients (D244).
- [x] G: 2D results have one line instead of side, region and volume (D245).
- [x] I: a report that is not approved is marked as a draft, on the page and on every page of the PDF; so are all PDFs of researchers (D246).
- [x] D: a question before approving an edit that contradicts the analysis (D247).
- [x] B: profile photo (D248).
- [x] H: 3D scans are checked for being a brain, with 0.5 (D249). **It stops only what is plainly no brain: two of eight made-up shapes got through.**
- [ ] **Not tested for H**: a real scan that is not a brain MRI, and a raw 3D scan with its skull. PIT_51 and PIT_29 on Ayesha's laptop would settle the second.

Before using it: `uv run alembic upgrade head` in `backend`, then restart the API and the worker.

## M8, security (2026-12-29, branch `m8-security`)

In simple words: accounts and sessions are harder to misuse, and every item of SECURITY.md was checked. Nobody but admins gets a new required step. Decisions from D250.
- [x] A: admin pages need two-factor; a banner suggests it to the others, never to Google accounts (D250).
- [x] B: sign-out after 30 minutes without activity, on the page and on the server (D251).
- [x] C: "Remember this device for 30 days" for the two-factor code (D252).
- D: **postponed until after the FYP.** Pull request #46 (Dependabot, Python packages) changes the libraries the 3D models run on (`torch`, `nnunetv2`, `SimpleITK`), and they stay as they are before the
  open house (owner's decision, 2026-12-29). The pull request stays open. Its backend check fails on GitHub; the cause was not looked into.
- [x] E: the newest audit entry is signed, outside the database (D253). Check: `uv run python -m app.cli audit-verify`.
- [x] F: security review with scanners and OWASP ZAP, `docs/security_review.md`: seven gaps fixed, eight open points listed (D254).
- [x] G: master key rotation and two-factor for everybody are listed as later work, each with why it waits.

## One BraTS case, three different errors (2026-12-29)

In simple words: the file was fine; the laptop had no memory left, and the app gave three wrong reasons for it. Decision D255.
- [x] The report model leaves memory before an upload is read, not only before the 3D models.
- [x] Too little memory is always told as that, and the reason is in the worker's log.
- [x] Tests with a BraTS-size study (240 x 240 x 155) through the real reading process, and a zip bomb against the real limits.
- [ ] Not looked at: the profile photo's reading process has the same weak spot (`photo_child.py`: any error is "could not be read").

## M9, a rented server for the open house (2026-12-30, branch `m9-server`)

In simple words: one script turns a rented GPU computer into our website at https://neuroscanai.space. Decisions D256 and D257.
- [x] Installer, start, stop, status, backup, restore, and a runbook for a beginner (`deploy/RUNBOOK.md`).
- [x] Settings for a public address, real emails and Cloudflare's visitor address; page `/about`; privacy notice for the server.
- [x] From 16 GB of graphics memory on, the 3D models and the report model stay loaded together.
- [x] CI installs the server on a fresh Ubuntu 22.04 and 24.04, without a GPU.
- [ ] Practice run on a real GPU with the tunnel, real emails and Google (owner, 2026-12-30). Report and steps: `docs/m9_server_plan.md`.

## Requirements for later milestones

Agreed during M1; each must be met (and tested) in the milestone named.

### M4 — frontend shell

- **Single-flight refresh** (D27, D32): at most one `POST /auth/refresh` may be in flight at a time.
  When the access token has expired, the first request that gets 401 starts the refresh; every other
  request waits for that same refresh and then retries once. Two parallel refreshes would present the
  same refresh token twice, which the server treats as theft and signs the user out. Also across browser
  tabs (for example with a lock in `navigator.locks` or a BroadcastChannel). Needs a test that fires
  several requests with an expired access token and checks exactly one refresh is sent.
  Met in commit 2 (D79, Vitest) and commit 5 (D91, two real browser tabs in Playwright).
- Every POST/PUT/PATCH/DELETE sends the `X-CSRF-Token` header, taken from `GET /auth/csrf` (D29).
- Email links carry the token after `#` (`/verify-email#token=...`, `/reset-password#token=...`); the
  pages read it from the fragment and post it to the API (D23). Met in commit 4 (D87), tested in
  Vitest and in the live browser flow.

### M5 and M6 — results and report pages

- **Disclaimer near the result** (owner's design review, 2026-12-15): the footer on every page keeps
  the disclaimer, and the results page (M5) and the report page (M6) also show it prominently next
  to the result itself, not only in the footer. Use the `disclaimer` text from `GET /scans/{id}`.
  Results page: met in M5 commit 3 (D98).

### M7 — export my data

- **Orientation in exported scans** (D104): the stored clean file always states an orientation. When
  `scans.orientation_missing` is true, the export must not present it as known (codes 0, or a note).
  Met in M7 commit 2 (D122).

### M7 — dashboard

- **Summary cards** on the dashboard (owner's design review, 2026-12-15), once the list endpoint
  exists: for example analyses this month, waiting or running, and uncertain results. Until then the
  dashboard stays as approved in M4. Met in M7 commit 1 (D120).

### M5 — upload page and results viewer

- **One file per upload** (D58): `POST /scans` takes exactly one file. A DICOM series of many files must
  be zipped in the browser before upload (for example with a streaming zip library, so a 500 MB series
  is never held in memory twice), or the user may pick a zip they made themselves. Both paths need a
  test. The file name is not sent. Met in commit 2 (D96): a folder in the browser suite and the live
  check, one file in the browser suite.

### Phase 3 — real models

- **Multi-sequence upload (T1c, T2, FLAIR; matched by patient and study)** (owner, 2026-12-15): the
  real 3D model is trained on BraTS and needs several MRI sequences per scan, not one volume.
  Patient and study identifiers are removed before anything is stored, so the matching has to
  happen in the sandboxed child, before the files are cleaned. The tables already allow it (D94,
  which also lists what is left to do).
- **Gatekeeper wording** (owner, 2026-12-15): when the real gatekeeper rejects a scan, the message says "We could
  not confirm this is a brain MRI", never a hard "this is not a brain MRI", because the gatekeeper refuses about
  0.8% of real brain scans. The text is `ErrorCode.NOT_BRAIN_MRI` in `backend/app/schemas/scans.py`.
  Changed already in M6 commit 1 (D111); keep it when the real gatekeeper arrives.
- **Register uploads to SRI24 (required integration step, shared by the segmentation model and CGVM)** (owner,
  2026-12-20): the real checker measures only masks on the SRI24 grid (D139, D144 rule 6); every other upload gets
  "cannot verify" for all its claims. Each 3D upload must be registered to SRI24 (and skull-stripped as BraTS is) before
  segmentation, so the mask lands on the atlas grid, or the mask is mapped there afterwards. BraTS-preprocessed files are
  already there. Needed before the app switches to the real checker. Met in "AI pipeline fixes and speed" (D239, D240): the mask is mapped.
- **Stored mask keeps its labels** (owner, 2026-12-20; D145): with the real segmentation model the mask is stored in the
  Dataset501 scheme (1 tumor core, 2 edema), not 0/1, so CGVM measures the tumor core. Until then the whole tumor.
- **Report writer and CGVM**: both plug into `backend/app/reports/registry.py` (D106, D107). The RAG package's report
  format is accepted as it is. Measure how long a report takes, and run a second worker if it holds up scans (D110).
- **Showing the real models' work** (owner, 2026-12-18):
  - "Try a sample" buttons with public scans whose licence allows sharing them, for demos without own data. Each sample
    shows its source and licence. They are run like an upload, so the result is the model's, not a stored answer.
  - Benchmark cases (public datasets with a ground-truth mask): prediction, ground truth, and a split view to compare
    both in the 3D viewer. Only for these cases; uploads have no ground truth.
  - Cine: a play button that steps through the slices.
  - Model card on the Research page: what each model was trained on, what it is for, its figures. Met in "M7 finished" (D220).
  - Benchmark results back in the app (D130). Met in "M7 finished" (D220): `docs/benchmarks/current_models.json`.
  - (The 3D tumor model: done in Block D, D217.) Optional: a 3D tumor model that can be turned, and tumor core versus whole-tumor volumes. The volumes need the
    multi-label 3D model (BraTS) and add fields to the facts card, so the facts card contract changes with them.
  - Related work, to be cited (not copied): github.com/atleekumaar/neuroscan-ai (MIT licence), a public project with
    similar features. Any code taken from it keeps its MIT notice.

### M3 onwards — one place for permissions (D49)

- Every "who may upload, view, download, delete" check lives in one central module. Endpoints ask it
  and never compare roles themselves, so the account tiers below change only that module.

## Notes for the SDS document

Changes to the design the SDS must describe (the SDS itself is written outside this repository).

- RAG library search (D165, 2026-12-23): ChromaDB is no longer used. `build_index.py` writes the chunks
  (`chunks.jsonl`) and their embeddings (one vectors file holding the embedding model name and the chunk file's
  fingerprint); the backend ranks the vectors by exact cosine similarity in numpy and merges that with BM25 keyword
  ranking (Reciprocal Rank Fusion, at most 2 passages per paper). Reason: one file instead of a database, no ChromaDB
  dependencies, exact search; same results on the rated test searches. Both files hold paper text and are built
  locally, never committed.
- Report format (D165): a report also has `background` (at most 2 general sentences from the library, each with its
  source's title, year and page) and `source_details`; a fallback report is labelled.

## Separate fixes for later

Small known bugs outside the current step; each gets its own commit when picked up (owner, 2026-12-23: not now).

None at the moment.

## Later improvements (after the core system works)

Not scheduled yet; picked up once M7, Phase 3 and M8 are done.

- **Pituitary background passages** (D164, owner 2026-12-23): the weakest v2 list, two of its four passages rated 0
  (chunk_0473, chunk_0461 in the 614-chunk index). Options: a better pituitary query, more general pituitary imaging
  papers in the library. Any change is rated again with the same blind rules.

- **Account tiers**:
  - Demo / student: instant sign-up, built-in sample scans only, no own uploads.
  - Researcher.
  - Clinician: needs admin approval; sign-up asks for a PMDC number, which an admin checks by hand.
    While waiting for approval, the account has demo access.
  - Admin.
  - A pre-approved "Demo Doctor" account for the open house.
- Open points to settle when this is planned:
  - Today registration lets anyone choose clinician; with tiers, clinician access waits for approval.
  - A shared Demo Doctor account at the open house should not be able to upload: visitors could upload
    real scans, and everyone with the password would see them. Sample scans only, or its data wiped after
    the event.
  - Where the PMDC number is kept and who can see it (it identifies a person).
- **One-click Google sign-in** (owner's request, 2026-12-15; part of "Account tiers" above, because it
  needs the demo account): like other apps, with no "Create account / finish sign-up" page.
  - The first Google sign-in creates the account immediately, as a demo account.
  - Consent is given by a line under the Google button: "By continuing, you agree to the Privacy
    notice", with a link to the notice.
  - The role is chosen afterwards, in a one-time welcome step inside the app. Clinicians wait for
    admin approval and have demo access until then.
  - Replaces the "finish sign-up" step of D47 and D93 (`/sign-up/google`,
    `POST /auth/google/sign-up`).
  - Consent checkbox (owner's answer, 2026-12-15): SECURITY.md section 11 asks for one, and a line
    under the button is weaker, so the checkbox moves to the welcome step.
- **Master key rotation script** (SECURITY.md section 9; left out of M3 because security features are
  frozen, D53): re-wrap every file data key and re-encrypt the TOTP secrets with a new MASTER_KEY in
  one transaction; the files themselves do not change. It waits because a mistake in it would make every stored scan unreadable, and the key has not leaked.
- **Worker in Docker** for the open-house packaging (D54): a Linux container, so the parser's memory
  limit also applies on Windows laptops.
- **Two-factor for all users**: required only for admins today (D250). It waits because the open-house judges make their own accounts, and nothing may add a step to their sign-up or sign-in.
- **A list of remembered devices** with "Forget this device" for a single one (D252 has "Forget all devices"). It waits because forgetting all does the same job in one step.
- **A copy of the signed audit entry on another machine** (D253). It waits because the app runs on one laptop, so there is no second machine to keep it.

## Waiting on the owner


- Try the real Google sign-in in a browser: "Sign in with Google" on https://localhost:8443/sign-in.
  All the pages Google can return to exist now (M4 commit 5); the browser suite covers them only
  against a fake API.
- Weekly: check whether a Pillow release fixes CVE-2026-137940; when it does, update Pillow and remove the
  `--ignore-vuln` from CI (D160).
- Install the GitHub CLI and sign in (`winget install GitHub.cli`, then `gh auth login`), so CI results
  and the pull request can be handled from the terminal.
- Branch protection on `main` once GitHub Pro is active (steps in the M0 hand-over).
