# NeuroScanAI security requirements

Target: OWASP ASVS 4.0 Level 2, covering the OWASP Top 10 (2021). Passwords and 2FA follow NIST SP 800-63B.
We say "tested against the OWASP Top 10", never "unhackable" or "HIPAA compliant".

## 1. Accounts and login
- Passwords hashed with Argon2id (argon2-cffi). Never stored or logged in plain text.
- Password rules: at least 12 characters, no forced symbols, reject the most common passwords, show a strength meter.
- Email verification required before first login.
- Error messages never reveal whether an email exists ("If an account exists, we sent an email").
- Failed logins: progressive delay after 5 failures, temporary lock after 10, email alert to the owner.
- Password reset: single-use random token, stored hashed, expires in 30 minutes, all sessions revoked after reset.

## 2. Two-factor authentication
- Authenticator app (TOTP, RFC 6238, pyotp). QR code at setup, confirm with a code before enabling.
- 10 one-time recovery codes, shown once, stored hashed.
- 2FA required for admin accounts, optional (encouraged) for others.
- No SMS codes (weak against SIM swap, and costs money).

## 3. Sign in with Google
- OpenID Connect via Authlib with PKCE, state and nonce checks; verify the ID token signature, issuer, audience and expiry.
- Link to an existing account only if Google says the email is verified.
- 2FA still applies to linked accounts that have it turned on.
- Client ID and secret come from `.env`. The owner creates them in Google Cloud Console.

## 4. Sessions
- Short-lived access token (JWT, 15 minutes) and refresh token (7 days).
- Both in cookies: HttpOnly, Secure, SameSite=Strict. Never in localStorage.
- Refresh tokens rotate on every use and are stored hashed. Reuse of an old token revokes the whole session family.
- CSRF protection on every state-changing request (double-submit token).
- Logout revokes the session server-side. "Sign out of all devices" button.

## 5. Access control
- Roles: clinician, researcher, admin. Checked on the server for every endpoint.
- Every scan, report and file query is filtered by owner. A user can never read another user's data by changing an ID.
- Public IDs are random UUIDs, not 1, 2, 3.
- Automated tests try to access another user's scan and must get 404.

## 6. Injection and input handling
- SQL: only SQLAlchemy ORM or bound parameters. No SQL built with f-strings or string joins. CI linting (bandit, semgrep) blocks it.
- All input validated by strict Pydantic models (types, lengths, allowed values). Unknown fields rejected.
- No `shell=True`, no `eval`, no pickle loading of uploaded data.
- File names from users are never used as paths. Files get server-generated UUID names.

## 7. Cross-site scripting and browser protection
- React escaping only. No `dangerouslySetInnerHTML`. LLM text is rendered as plain text.
- Strict Content-Security-Policy with nonces, plus HSTS, X-Content-Type-Options, Referrer-Policy,
  Permissions-Policy and frame-ancestors 'none'.
- CORS allows only the frontend origin.

## 8. Uploads
- Allowed: for a 2D image PNG and JPEG only (D192); for a 3D study a DICOM series (zip) or NIfTI (.nii, .nii.gz).
- Check real file type by magic bytes, not by extension.
- Size limits: 2D 20 MB, 3D 500 MB. Zip: max file count, max uncompressed size, compression-ratio check (zip bombs), no `../` paths.
  A `.nii.gz` may pass the ratio only while it unpacks to at most 128 MB (an all-zero T2, D181).
- Parsing happens in the worker with time and memory limits, never in the web process.
- DICOM de-identification (DICOM PS3.15 Basic Profile) before anything is stored: names, IDs, dates, institution removed.
  Burned-in text warning shown if the image type commonly has it.
- EXIF and metadata stripped from PNG/JPEG.

## 9. Encryption
- In transit: HTTPS with TLS 1.2 or higher. Development uses a local certificate (mkcert) behind Caddy.
- At rest: every uploaded scan, mask and report file encrypted with AES-256-GCM.
  Each file has its own random data key, which is encrypted by a master key (envelope encryption).
  The master key comes from the environment, never the database or repo. Key rotation script included.
- Sensitive database fields (e.g. TOTP secrets) encrypted at column level.
- Deleting a user deletes their data keys too, so any leftover copies cannot be read.

## 10. Denial of service
- Rate limits per IP and per account (Redis): login, register, reset, upload, report generation.
- Request body size limits. Timeouts on every external call.
- Inference queue with a per-user limit on concurrent jobs.

## 11. Privacy (GDPR-style)
- Consent checkbox and privacy notice at sign-up.
- Export my data (zip of scans, results, reports, account info, and the user's own security log entries: sign-ins,
  password and 2FA changes; nothing about other users, so failed attempts are listed without their IP address).
- Delete my data permanently (files, database rows, keys). Confirmation required.
- Export and account deletion ask for the password again, and for a 2FA code if it is on.
- LLM runs locally (Ollama). No scan data, report or prompt leaves the server. No analytics trackers.

## 12. Audit log
- Logged: login success/failure, 2FA changes, uploads, analyses, report views, downloads, deletions, admin actions.
- Append-only table; each entry stores the hash of the previous one, so tampering is detectable. Admin page verifies the chain.
  Known limits until the newest hash is also kept outside the database: deleting the newest entries, or rewriting every
  entry after a change with full database rights, is not noticed.
- Logs never contain passwords, tokens, keys or patient-identifying data.

## 13. LLM-specific
- Prompt injection: the LLM only receives the facts card and retrieved reference text. File names, DICOM text fields
  and user-typed notes never reach the prompt.
- LLM output is checked (CGVM) and shown with per-sentence status; it is never presented as a verified diagnosis.

## 14. Supply chain and CI
- Pinned dependencies with lock files. Dependabot enabled.
- CI on every push: tests, ruff, mypy, eslint, bandit, semgrep, pip-audit, npm audit, gitleaks (secret scanning), CodeQL.
- Branch protection on `main`: CI must pass.

## 15. Security testing (before the open house)
- Automated tests for: SQL injection payloads, XSS payloads, accessing another user's data, CSRF, brute-force lockout,
  token reuse, upload attacks (wrong type, zip bomb, path traversal, oversized file).
- OWASP ZAP baseline scan against the running app.
- Results written up in `docs/security-report.md` (useful for the final report and viva).
