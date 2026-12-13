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
