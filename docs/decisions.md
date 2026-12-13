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
