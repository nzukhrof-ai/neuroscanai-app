# Progress

Where the build stands, what was agreed, and what is next. Updated at the end of each step.
Reasons for individual choices are in `docs/decisions.md`; the rules are in `CLAUDE.md`,
`docs/SECURITY.md` and `docs/DESIGN.md`.

Last updated: 2026-12-13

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

## M1 — backend core (in progress)

Goal in simple words: people can register, confirm their email, log in, stay logged in safely,
log out, get locked out after too many wrong passwords, and reset a forgotten password.
Every step is tested. Emails arrive in Mailpit. No screens yet (those come in M4).

Work happens on branch `m1-backend-core`; a pull request is opened at the end.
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
| Pull request | Not opened yet: the GitHub connector cannot see the private repository (404) and the GitHub CLI is not installed. Text prepared; the owner opens it (see "Waiting on the owner") |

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

## Requirements for later milestones

Agreed during M1; each must be met (and tested) in the milestone named.

### M4 — frontend shell

- **Single-flight refresh** (D27, D32): at most one `POST /auth/refresh` may be in flight at a time.
  When the access token has expired, the first request that gets 401 starts the refresh; every other
  request waits for that same refresh and then retries once. Two parallel refreshes would present the
  same refresh token twice, which the server treats as theft and signs the user out. Also across browser
  tabs (for example with a lock in `navigator.locks` or a BroadcastChannel). Needs a test that fires
  several requests with an expired access token and checks exactly one refresh is sent.
- Every POST/PUT/PATCH/DELETE sends the `X-CSRF-Token` header, taken from `GET /auth/csrf` (D29).
- Email links carry the token after `#` (`/verify-email#token=...`, `/reset-password#token=...`); the
  pages read it from the fragment and post it to the API (D23).

## Waiting on the owner

- `SESSION_SECRET` is not seen in `.env`: the API refuses to start with "session_secret Field required".
  Likely cause: the line was added with `>>` or `echo ... >>`, which in Windows PowerShell 5.1 writes
  UTF-16 that the settings reader cannot see; or it went into another `.env` (for example `backend\.env`).
  Fix: open the repo-root `.env` in VS Code, delete any broken SESSION_SECRET line, and run from the repo
  root: `Add-Content .env ("SESSION_SECRET=" + (py -3.11 -c "import secrets; print(secrets.token_urlsafe(48))")) -Encoding utf8`
  Also in `.env`: set `TRUSTED_PROXIES=127.0.0.1` and `NEXT_PUBLIC_API_URL=https://localhost:8443`.
- Create the local HTTPS certificate (README, step 2): `winget install FiloSottile.mkcert`,
  `mkcert -install`, then the `mkcert -cert-file ...` line. Then `docker compose up -d` starts Caddy.
- Open the M1 pull request (`m1-backend-core` into `main`):
  https://github.com/nzukhrof-ai/neuroscanai-app/compare/main...m1-backend-core?expand=1
  Title: "M1: backend core (accounts, sessions, password reset, local HTTPS)". Or, once the GitHub CLI
  is installed, ask Claude to open it. Alternatively give the claude.ai GitHub connector access to this
  repository.
- Check the CI results for `61fd226` and `32e6f9b`.
- Install the GitHub CLI and sign in (`winget install GitHub.cli`, then `gh auth login`), so CI results
  and the pull request can be handled from the terminal.
- Branch protection on `main` once GitHub Pro is active (steps in the M0 hand-over).
