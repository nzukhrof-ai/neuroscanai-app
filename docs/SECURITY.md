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
- 2FA required for admin accounts, optional (encouraged) for others. Without it an admin gets no admin page or API (D250).
- No SMS codes (weak against SIM swap, and costs money).
- "Remember this device for 30 days" (D252): off unless ticked, skips only the code, never for admins. Signed, HttpOnly, Secure cookie; only a hash on the server. Forgotten on a new password, when
  2FA is turned off or reset, on an account lock, on "Sign out of all devices" and on "Forget all devices".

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
- Signed out after 30 minutes without mouse, keyboard or touch, with a warning at 28 (D251). The server has its own limit of 32 minutes. A running analysis goes on.
- Logout revokes the session server-side. "Sign out of all devices" button.

## 5. Access control
- Roles: clinician, researcher, admin. Checked on the server for every endpoint.
- The model evaluations (`GET /evaluations`, D219) are for researchers and admins; a clinician gets 403.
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
  Permissions-Policy and frame-ancestors 'none'. HSTS in production only (`APP_ENV=production`): on localhost it would cover every other local port.
- CORS allows only the frontend origin.
- On the rented server (D256) no port is open: visitors come through a Cloudflare Tunnel to Caddy on 127.0.0.1. The visitor's address is read from CF-Connecting-IP only there. Cloudflare decrypts the
  traffic on its way, so only public demo scans are uploaded there.

## 8. Uploads
- Allowed: for a 2D image PNG and JPEG only (D192); for a 3D study a DICOM series (zip) or NIfTI (.nii, .nii.gz).
- Check real file type by magic bytes, not by extension.
- Size limits: 2D 20 MB, 3D 500 MB. Zip: max file count, max uncompressed size, compression-ratio check (zip bombs), no `../` paths.
  A `.nii.gz` may pass the ratio only while it unpacks to at most 128 MB (an all-zero T2, D181).
- Parsing happens in the worker with time and memory limits, never in the web process.
- A 3D study is checked for being a brain before any other model runs (D249). It stops files that are plainly no brain and is no proof: two of eight made-up shapes got through, and no
  real scan of another body part was tested.
- DICOM de-identification (DICOM PS3.15 Basic Profile) before anything is stored: names, IDs, dates, institution removed.
  Burned-in text warning shown if the image type commonly has it.
- Compressed DICOM (D226): JPEG baseline, JPEG lossless, JPEG-LS and JPEG 2000 only, decoded in the same sandboxed child with its time and
  memory limits. The size written inside the compressed data is read first and must match the DICOM header, which was checked against the
  size limits, so a small file cannot unpack to a huge image. A "deflated" DICOM file has the unpacked size and ratio limits of a zip.
  De-identification and the burned-in text warning are the same as for uncompressed files. The warning reads the DICOM tags, not the pixels.
- An upload with several series (D227): the user picks the T1C and the T2 from a list, and all other series are deleted with their keys in the
  same transaction. Without a choice everything is deleted 45 minutes after the upload. Until then each usable series is an encrypted raw file in quarantine;
  the others are not kept. The list (encrypted too) holds the description, modality, number of images and date of each series, and a small
  picture of the middle slice made from the pixels only. A description that holds the patient's name, an ID, the birth date or the accession
  number is left out. Patient, study and series identifiers are only compared, as hashes with a random key that is used once and not stored.
  All limits above stay, and an upload may hold at most 50 series. The audit log has counts only.
- EXIF and metadata stripped from PNG/JPEG.
- Profile photo (D248): PNG or JPEG by magic bytes, at most 5 MB. Decoded in a separate process without secrets, with a time limit and (on Linux) a memory limit, never in the web process.
  Only a new JPEG made from the pixels is stored; the original is not kept.
- A refused zip gets the one reason that applies (D244). The safety checks of every file come before any check of what is in it.

## 9. Encryption
- In transit: HTTPS with TLS 1.2 or higher. Development uses a local certificate (mkcert) behind Caddy.
- At rest: every uploaded scan, mask, 3D model (the surfaces of the 3D view, D217), 2D image as the models saw it (D258) and report file encrypted with AES-256-GCM.
  Each file has its own random data key, which is encrypted by a master key (envelope encryption).
  The master key comes from the environment, never the database or repo. A script to change the key is later work (docs/progress.md).
- Sensitive database fields (e.g. TOTP secrets) encrypted at column level.
- Patient details (D207): one AES-256-GCM value per scan in the table `patient_details`, with its own random data key, wrapped by a key
  derived from the master key. Both are bound to the scan, and every save makes a new data key.
- Report edits, approvals and warnings before approving (D212, D213, D247): one AES-256-GCM value per row in `report_edits`, `report_approvals` and `report_approval_warnings`, each with its own data key wrapped by a
  key derived from the master key and bound to the row.
- Profile photo (D248): one AES-256-GCM value per account in `profile_photos`, with its own data key wrapped by a key derived from the master key. Both are bound to the user.
- Deleting a user deletes their data keys too, so any leftover copies cannot be read.

## 10. Denial of service
- Rate limits per IP and per account (Redis): login, register, reset, upload, report generation.
- Request body size limits: uploads have their own (section 8), everything else 1 MB (D254). Timeouts on every external call.
- Inference queue with a per-user limit on concurrent jobs.

## 11. Privacy (GDPR-style)
- Consent checkbox and privacy notice at sign-up.
- Export my data (zip of scans, results, reports, account info, and the user's own security log entries: sign-ins,
  password and 2FA changes; nothing about other users, so failed attempts are listed without their IP address).
- Delete my data permanently (files, database rows, keys). Confirmation required.
- Export and account deletion ask for the password again, and for a 2FA code if it is on.
- LLM runs locally (Ollama). No scan data, report or prompt leaves the server. No analytics trackers.

### Patient details entered by the clinician (D207 to D210)
- What: patient name, patient ID, age, sex, referring doctor, clinical indication, exam date. All optional at upload; name and ID are needed to approve the report. Never a date of birth.
- Where: only in the table `patient_details`, encrypted (section 9). Not in the scan file, facts card, stored report, logs or file names.
- Who sees them: only the clinician who uploaded the scan. Admins do not; another user's request answers 404.
- Where they are shown: in the header and Clinical indication of the report and its PDF, added when it is opened; in the form that changes them;
  the patient ID in History; name and ID on the Dashboard of the user who uploaded the scan (D231); in the owner's data export, labelled as identifying a person.
  Each loaded page of History or the Dashboard that shows any writes one audit entry.
- Pre-filling: the browser reads the tags of the first DICOM slice and fills in the form for the clinician to check. Nothing is sent by that. The
  details go to the server on their own, after the scan was accepted. An error reply names the field and never repeats a value.
- Deleted with the scan, with the account, or on their own by emptying the form.
- The uploaded DICOM file still holds its own tags until it is processed: it waits encrypted, only the sandboxed reader opens it (it compares
  the patient ID of T1C and T2 in memory, D177), and it is deleted after that. No AI step gets it.

### Full name of the user (D231)
- Optional, up to 120 characters, typed by the user and not checked. Shown to the user only: top bar, dashboard, profile page. In the data export; deleted with the account.
- The audit log records that it changed (`account.name_changed`), never the name. No AI step gets it.

### Profile photo (D248)
- Optional. Shown to the user only: dashboard and Settings. In the data export; deleted with the account. No AI step gets it.
- The audit log records that it was added, changed or removed, nothing about the picture.

### Report edits and approvals (D212, D213)
- Who: only the owner of the scan, with a verified email and the clinician role. Researchers and admins read a report of their own, nothing more.
- Edits are only ever added. The AI's own text is never changed, and each edit keeps the old and new sentence, both statuses and the warnings that were shown.
- The server refuses an approval while the patient's name or ID is missing or cannot be read (D224). It opens the details for this in memory only.
- An edit that contradicts the analysis on the tumor is asked about before approving (D247). The answer is kept; it never blocks.
- Until it is approved, a report and every page of its PDF are marked as a draft (D246). Researchers and admins cannot approve, so theirs always are.
- The typed name on an approval is not proof of identity; the account behind it is in the audit log.
- A damaged edit blocks the report instead of showing the AI's sentence as if nobody had changed it.
- No AI step reads them. Deleted with the scan or the account; in the owner's data export.

## 12. Audit log
- Logged: login success/failure, 2FA changes, uploads, analyses, report views, downloads, deletions, admin actions, and patient details
  added, viewed, changed or deleted (scan, field names and where shown; never a value).
- Report edited, approved, approval removed: ids, number of edits and warnings, the kind of warning before approving and the choice, and what ended the approval. Never a sentence or a name.
- Processing record (D221): `scan.finished` and `report.finished` also name the processor (CPU or GPU), the time of each step and one checksum over the
  model files. No patient data. In full only in the owner's data export; never on a clinical page.
- 3D model of the 3D view: built, or not built with a fixed reason code. Opening it is `scan.file_viewed` with the file `mesh`.
- Append-only table; each entry stores the hash of the previous one, so tampering is detectable. Admin page verifies the chain.
- The newest entry is signed every minute with `AUDIT_HEAD_KEY` and kept outside the database (D253), so deleted newest entries and a log written anew show too. Check: `uv run python -m app.cli audit-verify`.
  Known limits: the last minute; somebody who has the key and the file; the file put back to an older one.
- Logs never contain passwords, tokens, keys or patient-identifying data. The access log leaves out what follows the "?" of an address, and database errors leave out the values (D254).

## 13. LLM-specific
- Prompt injection: the LLM only receives the facts card and retrieved reference text. File names, DICOM text fields
  and user-typed notes never reach the prompt. The worker, which runs every AI step, never reads the patient details
  (`backend/tests/test_patient_privacy.py`).
- LLM output is checked (CGVM) and shown with per-sentence status; it is never presented as a verified diagnosis.

## 14. Supply chain and CI
- Pinned dependencies with lock files. Dependabot enabled.
- CI on every push: tests, ruff, mypy, eslint, bandit, semgrep, pip-audit, npm audit, gitleaks (secret scanning). Semgrep replaces CodeQL, which is not free for private repositories.
- Branch protection on `main`: CI must pass.

## 15. Security testing (before the open house)
- Automated tests for: SQL injection payloads, XSS payloads, accessing another user's data, CSRF, brute-force lockout,
  token reuse, upload attacks (wrong type, zip bomb, path traversal, oversized file).
- OWASP ZAP baseline scan against the running app.
- Results written up in `docs/security_review.md` (useful for the final report and viva).
