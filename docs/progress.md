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
| Commit 1: database | Done: `5d42917`, pushed to `m1-backend-core`; 32 tests pass locally. CI result on GitHub not yet checked |
| Commit 2: accounts | Not started |
| Commit 3: sessions | Not started |
| Commit 4: reset, HTTPS, docs | Not started |
| Pull request | Not started (opened after commit 4) |

What commit 1 delivered:
- Tables `users`, `refresh_tokens`, `email_tokens`, `audit_log` (migration `0001`), applied to the
  development database.
- Lowercase emails enforced in the model and the database (unique index on `lower(email)`, check constraint).
- Random UUID ids, UTC timestamps everywhere.
- Audit log hash chain with verification; the database refuses UPDATE, DELETE and TRUNCATE on it.
- Tests against a real PostgreSQL `neuroscan_test` database; CI has its own Postgres service.
- `.claude/settings.json`, and certificate and key files blocked by `.gitignore` and gitleaks (tested).

From the agreed additions, done so far: lowercase emails, UTC timestamps, hash-chained audit table,
key-file protection for mkcert. Left for commits 2 to 4: trusted proxy IP, dummy Argon2 verify,
Argon2id parameters, constant-time token comparison, pinned JWT algorithm, HTTPS with mkcert and Caddy.

Found and fixed during commit 1:
- On Windows, `localhost` made every database connection wait about 60 seconds (IPv6 tried first).
  `.env.example` and the owner's `.env` now use 127.0.0.1 (decision D16).
- `verify_chain` left a database cursor open when it found a broken entry; it now always closes it.

### Waiting on the owner

- Install the GitHub CLI and sign in (`winget install GitHub.cli`, then `gh auth login`), so CI results
  and the pull request can be handled from the terminal.
- Branch protection on `main` once GitHub Pro is active (steps in the M0 hand-over).
