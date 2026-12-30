# API reference — accounts, sessions, two-factor authentication, Google, scans, reports (M1 to M7)

For whoever builds the frontend (M4) or tests the API by hand. The reasons behind each rule are in
`docs/decisions.md` (D-numbers below). Interactive docs, development only: https://localhost:8443/docs

## Basics

- Base URL in development: `https://localhost:8443` (Caddy, HTTPS). The API itself listens on
  `127.0.0.1:8000` and is not meant to be called directly.
- The frontend is served from the same address (D75): Caddy sends `/auth/*`, `/scans*`, `/health`,
  `/docs*` and `/openapi.json` to the API and everything else to Next.js. The page calls the API
  with relative URLs (`fetch("/auth/me")`); frontend pages never use those path prefixes.
- Request and response bodies are JSON. Unknown fields in a request are refused with 422.
- Emails are stored lowercase; `Sana@Example.com` and `sana@example.com` are the same account.
- Every `fetch` must use `credentials: "include"`: the session lives in cookies, never in JS.

### Cookies (set by the API, D28)

| Cookie | Holds | Readable by the page | Path | Lifetime |
|---|---|---|---|---|
| `__Host-ns_access` | access token (JWT) | no (HttpOnly) | `/` | 15 minutes |
| `__Secure-ns_refresh` | refresh token | no (HttpOnly) | `/auth` | 7 days, never past 30 days after login |
| `__Host-ns_csrf` | CSRF token | yes | `/` | 7 days |
| `__Host-ns_google_flow` | binds Google's answer to this browser | no (HttpOnly) | `/` | 10 minutes; **SameSite=Lax** (Google returns with a cross-site navigation) |
| `__Host-ns_google_pending` | the "link" or "finish sign-up" step after Google | no (HttpOnly) | `/` | 10 minutes |
| `__Host-ns_login_code` | sign-in challenge between password and code (2FA) | no (HttpOnly) | `/` | 5 minutes, single use |

All are `Secure`, and `SameSite=Strict` except the Google flow cookie.

`__Host-ns_device` (HttpOnly, SameSite=Lax, path `/`, 30 days): only after "Remember this device" (D252). Lax because Google's callback comes from another site.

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
| 403 | CSRF token missing or wrong; email not confirmed (login); account may not do this | `{"detail": "..."}` |
| 404 | Not found, or not yours (the two look the same) | `{"detail": "..."}` |
| 413 | Upload too large | `{"detail": "..."}` |
| 415 | Upload type not accepted | `{"detail": "..."}` |
| 422 | Input refused (validation, weak password) | `{"detail": [{"loc": [...], "msg": "...", ...}]}` |
| 429 | Too many requests, or account locked. The text does not say how long: add it from the `Retry-After` header (seconds) | `{"detail": "..."}` |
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
Body: `{"email", "password"}`. 200 `{"id", "email", "role", "two_factor_enabled", "has_password"}`
and sets the session cookies.
- 202 `{"code_required": true, "detail": "..."}` when the account has the authenticator app on: no
  session yet; the `__Host-ns_login_code` cookie is set. Show the code field and call
  `POST /auth/login/2fa`.
- 401 `Email or password is incorrect.` (same for unknown emails).
- 403 if the email is not confirmed yet (only after a correct password).
- 429 with `Retry-After` while locked.

From the 6th failure in a row each attempt is answered more slowly (up to 30 s); show a waiting
state, do not retry automatically. Locks: after 10 failures (15 minutes), then after every 3 more
(30, then 60 minutes). Success or a password reset clears everything (D21, D26). Limits: 50 per
15 minutes per IP, 20 per 15 minutes per email.

### `POST /auth/login/2fa`
Body: `{"code"}`: 6 digits from the app, or a recovery code (`XXXX-XXXX-XXXX-XXXX`; case, spaces and
hyphens do not matter). Needs the `__Host-ns_login_code` cookie from the password step.
- 200 like a normal login (session cookies set, challenge cookie cleared).
- 401 `The code is incorrect...`: try again (same challenge).
- 401 `The sign-in has expired...`: the challenge is gone (5 minutes passed, 5 wrong codes, the
  account locked, or the password was reset). Go back to the password step.
- 429 with `Retry-After` while locked.

Wrong codes count toward the same delay and lockout as wrong passwords (D41). A code is accepted
from 30 seconds before to 30 seconds after the phone's current one, and only once. Signing in with a
recovery code uses it up and emails the owner. Limit: 50 per 15 minutes per IP.

Optional `"remember_device": true` (default false, D252): also sets `__Host-ns_device` for 30 days. On that browser `POST /auth/login`, `POST /auth/google/link` and Google's callback then sign in
without asking for the code. The password (or Google) is always asked for. No effect for admins.

### `POST /auth/refresh`
No body; uses the refresh cookie. 204 with new cookies, or 401 (cookies cleared): sign in again.
**Single flight (D32):** never send two refreshes at once, across tabs too. The first request that gets
401 refreshes; the others wait for it and retry once. A second refresh with the same token looks like
theft and ends the session.

### `GET /auth/me`
200 `{"id", "email", "full_name", "role", "two_factor_enabled", "has_password", "photo_changed_at", "suggest_two_factor"}` or 401. `suggest_two_factor`: show the dashboard's two-factor banner (D250). `full_name` is null until the user enters one, `photo_changed_at` without a profile photo.

### `PUT /auth/me/name`
Body: `{"full_name": "Dr. Example"}`; null or an empty text removes it. Up to 120 characters. 200 with the same answer as `GET /auth/me`; 422 if it cannot be
used, without repeating the value; 429 after 60 changes an hour. In the audit log as `account.name_changed`, without the name (D231).

### `POST /auth/me/dismiss-two-factor-tip`
Closes the dashboard's two-factor banner for good (D250). No body. 200 with the same answer as `GET /auth/me`.

### `GET`, `PUT` and `DELETE /auth/me/photo`
Your own profile photo (D248); there is no address for anybody else's. `GET`: 200 `image/jpeg`, 404 without one, 500 when it is damaged (remove it, then add it again).
`PUT`: the PNG or JPEG itself as the body, `Content-Type: application/octet-stream`, at most 5 MB. It is stored as a new square JPEG of at most 512 x 512, made from the pixels only.
`PUT` and `DELETE` answer 200 like `GET /auth/me`. 413 too large; 415 not a PNG or JPEG; 422 damaged or too many pixels; 429 after 30 tries an hour.
Audited as `account.photo_added`, `account.photo_changed`, `account.photo_removed`, without anything about the picture.

### Confirming the owner (D123)
Some calls must not be possible with a stolen session alone. Their body has `password` (left out for accounts without one,
which must have signed in within the last 10 minutes) and `code` (only with 2FA on; a recovery code works too):

| Answer | When |
|---|---|
| 401 `Password is incorrect.` or `The code is incorrect. ...` | counts toward the sign-in lockout |
| 401 `Enter a code from your authenticator app.` | 2FA is on and no code was sent; not counted |
| 403 `For your security, sign in again before you do this.` | no password, and the last sign-in is too long ago |
| 429 | locked, or more than 20 attempts in 15 minutes per account (shared with `/auth/2fa`) |

### `POST /auth/me/export`
Body: `{"password", "code"}`, see "Confirming the owner".
200 `application/zip`, as an attachment named `neuroscanai-data-<date>.zip`: your account, scans, results and reports (D122).
Made while it is sent and never stored, so there is no `Content-Length`; a reply that breaks off is a failed download.

| In the zip | What |
|---|---|
| `README.txt` | what is inside, and what must not be read into it |
| `account.json` | the account, a linked Google account, sessions. No secrets or hashes |
| `photo.jpg` | your profile photo, if any. If it is damaged, `account.json` has `photo_could_not_be_read` |
| `security-log.json` | your own entries of the security log, oldest first: `[{"time", "event", "details"}]`. Sign-ins, password and 2FA changes, earlier exports. A change made by an administrator says only `"by": "administrator"`. Failed attempts (`auth.login_failed`, `auth.account_locked`, `auth.refresh_token_reused`) have no `ip` (D127) |
| `scans/<date>_<scan id>/result.json` | the same as `GET /scans/{id}`, plus `orientation`, `mri_sequence`, `technical_details` (all the models stored: files, settings, processor, time of each step, raw numbers; null for a test model, D179, D221), `report_technical_details` (the same for the report), `files`, `files_that_could_not_be_read` |
| `.../image.png` or `image.nii.gz`, `outline.nii.gz` | the stored image and outline of a finished scan |
| `.../report.json`, `report.pdf` | the finished report: the same as `GET /scans/{id}/report`, and its PDF. Both have the patient details in the header |
| `.../report_review.json` | your edits (old and new sentence, warnings) and approvals with the name you entered, if any (D212, D213) |
| `.../patient_details.json` | the patient details of this scan, if any: `{"note", "patient_details"}`. The note says that they identify a person (D209) |

`orientation` is `{"known", "note"}`, `mri_sequence` is `{"label", "known", "note"}`; `known` is always false for the sequence (D94).
A damaged file is left out and named. The raw upload and the log entries about scans and reports are not inside. 429 after 5 exports an hour per
account (`Retry-After`). In the audit log as `account.data_exported`.

### `POST /auth/me/delete`
Body: `{"password", "code", "confirm": true}`, see "Confirming the owner". Deletes the account with every scan, result, report,
file and key, at once and without undo (D124). 204, clears the session cookies; every other session ends too. The owner gets an
email. 403 for admins, who give up that role first. In the audit log as `account.deleted`.

### `POST /auth/activity`
The user did something with mouse, keyboard or touch (D251). No body. 204, or 401. The page sends it at most once a minute. Only this keeps a session from ending without activity: 32 minutes after
the last one (or after signing in) every request answers 401 and `POST /auth/refresh` ends the session. Other requests and refreshes do not count.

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

## Two-factor authentication (signed in, CSRF header)

`password` is the account's current password. Accounts without a password (created with Google, M2
commit 4) leave it out and must have signed in within the last 10 minutes, otherwise 403
`For your security, sign in again...`. A wrong password or code here counts toward the lockout (except
in `/confirm`). Limit: 20 calls per 15 minutes per account. 409 when the state does not fit (already on,
not on, setup not started).

These endpoints answer 401 for two different things: `Sign in to continue.` (the access token has
expired: refresh, then send again) and a wrong password or code (`Password is incorrect.`, `The code is
incorrect...`: show it, never send it again, or a wrong password would count twice). The frontend
refreshes only on the first (D90).

### `POST /auth/2fa/setup`
Body: `{"password"}`. 200 `{"otpauth_uri", "secret"}`. Draw the QR code from `otpauth_uri` in the page
(done in M4, D92: never sent to another service to be drawn); show `secret` for typing in by hand.
Nothing is switched on yet; calling it again makes a new secret.

### `POST /auth/2fa/confirm`
Body: `{"code"}` from the app. 200 `{"recovery_codes": [10 codes], "detail"}`: the app is on, the
user's other sessions end (this one stays), and an email is sent. Show the codes once, with a way to
copy or download them; they cannot be shown again. 401 for a wrong code (not counted).

### `POST /auth/2fa/recovery-codes`
Body: `{"password", "code"}`. 200 with 10 new codes; the old ones stop working. Email sent.

### `POST /auth/2fa/disable`
Body: `{"password", "code"}` (a recovery code works too). 200 `{"message"}`: off, recovery codes
deleted, other sessions ended, email sent. 403 for admins (they must keep it on).

### `GET` and `DELETE /auth/2fa/devices`
D252. `GET`: `{"count": 1}`, the browsers that skip the code. `DELETE`: forgets them all, 204; no password, because it only takes rights away.

## Sign in with Google

Off (404) unless `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set. The user and reply rules are in
D45 to D48.

### `GET /auth/google/start`
Open it as a page (a link, or `window.location`), never with `fetch`: it sends the browser to Google.

### `GET /auth/google/callback`
Google sends the browser here; it is never called by the page. It sends the browser on (303) to:

| Frontend page | Meaning | Next call |
|---|---|---|
| `/` | signed in (session cookies set) | `GET /auth/me` |
| `/sign-in/code` | the account has 2FA | `POST /auth/login/2fa` |
| `/sign-in/google/link` | an account with this email exists | `GET /auth/google/pending`, then `POST /auth/google/link` |
| `/sign-up/google` | no account yet | `GET /auth/google/pending`, then `POST /auth/google/sign-up` |
| `/sign-in?error=<code>` | did not work | show a message for the code |

Error codes: `google_cancelled` (cancelled at Google), `google_expired` (took over 10 minutes, used
twice, or finished in another browser: start again), `google_failed` (Google could not be reached or
its answer failed a check), `google_email_not_verified`, `google_other_account` (this account is
linked to a different Google account), `google_cannot_link`.

Note for M4: after the redirect the first page load does not carry the Strict session cookies
(the navigation started at Google); the page's own `fetch` calls do. So the page asks
`GET /auth/me` instead of relying on server-side rendering of that first request.

### `GET /auth/google/pending`
200 `{"kind": "link" | "sign_up", "email"}` for the page to show which account it is about; 401 when
the step has expired (start again).

### `POST /auth/google/link`
Body: `{"password"}` of the existing account with that email. 200 like login (Google is linked, the
owner gets an email), or 202 `code_required` if the account has 2FA. 401 wrong password (counts toward
the lockout, the step stays open), 429 locked, 401 `This step has expired...`. Forgot the password:
reset it first, then sign in with Google again.

### `POST /auth/google/sign-up`
Body: `{"role": "clinician" | "researcher", "consent": true}`. 200 like login; the account has no
password (`has_password: false`; a password reset can add one). 409 if the email was registered in the
meantime. Limit: 10 per hour per IP (as register).

## Administration (admins only) — M7

Other roles get 403 everywhere. Under `/auth`, because `/admin` is the page (D75). Nothing here leads to a scan or report.

### `GET /auth/admin/users?limit=25&after=<next>&email=<part>`
200 `{"users": [...], "total", "next"}`, newest first. A user is `{"id", "email", "role", "email_confirmed",
"two_factor_enabled", "created_at"}`. 400 for an `after` that this API did not hand out.

### `POST /auth/admin/users/{id}/role`
Body: `{"role": "clinician" | "researcher", "password", "code"}`; password and code are the admin's own, see "Confirming the
owner". 200 with the user, who gets an email. 409 when the account is an admin's (command line only), has the role already, or has not
confirmed its email; 404 when it no longer exists.

### `POST /auth/admin/users/{id}/reset-2fa`
Body: `{"password", "code"}` of the admin. Turns the authenticator app off and ends every session of the user, who gets an email.
200 with the user. 409 when it is not on, or for an admin's account; 404 as above.

### `GET /auth/admin/audit?limit=50&before=<next>&group=<group>&user=<id>`
200 `{"entries": [...], "next"}`, newest first. An entry is `{"id", "time", "event", "actor", "user", "details"}`. `actor` did it,
`user` is whom an administrator's action was about; both are `{"id", "email"}` or null, and `email` is null once the account is
deleted. `group`: `auth`, `account`, `scan`, `report`, `patient` or `admin`. `user` finds entries by and about an account.

### `POST /auth/admin/audit/verify`
Recomputes the whole chain. 200 `{"ok", "entries_checked", "first_broken_id", "checked_at"}`. 10 an hour per admin. What it cannot
notice: D126.

Looking at either list is in the audit log too, at most once in 10 minutes per admin and list.

## Scans (signed in; CSRF header on POST and PUT) — M3

Who may do what is decided by `app/core/permissions.py` (D49, D56). Everyone sees only their own
scans: another user's scan id answers exactly like an unknown id (404 `Scan not found.`).

### `POST /scans`
The file itself is the request body: `Content-Type: application/octet-stream` (no form, no file
name; the name is never sent or stored, D51). Example in the browser:
`fetch(url, {method: "POST", body: file, credentials: "include", headers: {"Content-Type": "application/octet-stream", "X-CSRF-Token": token}})`.
This endpoint is for one 2D image: PNG or JPEG only (D192). The type is found from the file's first bytes, not
its name. DICOM (one file or a zip) is 415 "For 2D, upload a PNG or JPEG. DICOM scans go under 3D study."; NIfTI
is 415 "For 2D, upload a PNG or JPEG. NIfTI scans go under 3D study.". Both go into a 3D study (below, D171, D177).

202 `{"scan_id": "<uuid>", "status": "queued"}` with `Location: /scans/<uuid>`. The file is encrypted
into quarantine (D50) and queued; poll `GET /scans/{id}`.

| Status | When |
|---|---|
| 400 | Empty file, or a malformed `Content-Length` |
| 403 | CSRF token missing, or the account may not upload |
| 413 | The image is over 20 MB (checked from `Content-Length` and while streaming); each file of a 3D study: 500 MB |
| 415 | Not `application/octet-stream`, or not a PNG or JPEG |
| (none) | Cancelled or cut off in the middle: nothing is kept, and it still counts toward the hourly limit |
| 429 | Already 2 scans waiting or being analysed; or more than 20 uploads an hour per account / 60 per IP (`Retry-After`) |

### `POST /scans/studies` (3D study, D177)
The T1C of a new 3D study, as the raw body like `POST /scans`. Only a zip of a DICOM series or NIfTI
(`.nii`, `.nii.gz`); anything else is 415 "A 3D study takes NIfTI files ...". 202
`{"scan_id": "<uuid>", "status": "awaiting_files"}` with `Location`. Nothing is queued yet: the study waits
30 minutes (from this upload) for its T2, then it is deleted (`failed`, `study_incomplete`). A waiting study
counts as one of the user's 2 active scans. Audited as `scan.uploaded` with `"sequence": "t1c"`.

The upload page can fill both files from one case folder by their names (D194). That happens in the browser: the API gets
two separate files, never a folder or a file name, and does not check that the T1C is really a T1C.

### `POST /scans/studies/examination` (D227)
A 3D study from one upload with a whole examination: a zip of its DICOM files, as the raw body; anything else is 415. 202
`{"scan_id": "<uuid>", "status": "queued"}` with `Location`. Limits as for the T1C. The worker lists the series, and the study then waits for
the choice below. Without a usable T1C and T2 (at least two usable series) it is `rejected` with `no_usable_series`.

### `PUT /scans/{id}/sequences/t2`
The T2 of one of your own waiting studies, as the raw body. 202 `{"scan_id": "<uuid>", "status": "queued"}`;
the study is queued. Each file has its own format (a DICOM zip T1C and a NIfTI T2 is allowed). Does not need a
free slot (the study already holds one). The worker then checks that the files belong together: both 3D; the
same patient and examination where both record them (DICOM; compared in the sandboxed child, never stored); not
the same series or image twice; the same voxel grid (shape, spacing, position, orientation, within 0.001 mm per
voxel step and 0.05 mm at the origin). Otherwise the study is `rejected` with `study_not_3d`, `study_mismatch`,
`study_same_image` or `study_different_grid`. Files on different grids are refused, never resampled.

| Status | When |
|---|---|
| 400 | A sequence other than `t2` (`t1c` starts a study; other sequences are not taken yet) |
| 404 | `3D study not found.`: no such scan, another user's, or a single upload |
| 409 | The study is no longer waiting (complete, finished, failed), or this file has arrived already |
| 413, 415, 429 | As for `POST /scans`; 415 also for a file that cannot hold a volume |
| 422 | Not an MRI sequence name |

### `POST /scans/{id}/sequences/t2/missing` (D181)
Starts one of your own waiting studies without a T2, with the T1C alone. No body. 202
`{"scan_id": "<uuid>", "status": "queued"}`. Only on the user's word: a T2 that does not arrive never starts the study by
itself. The result carries `study.t2_warning`. The upload page does not offer this (D193): there the T2 is required. 404 and 409 as above. Audited as `scan.study_without_t2`.

A T2 whose voxels all have one value is taken like any other file; the study is analysed as if it had none, with the
same warning.

### `GET /scans/{id}/series` (D227)
When an upload of a study holds several series, the study does not go on by itself: its status becomes `choosing_series`. This holds for a whole
examination and for a zip sent as the T1C or as the T2. 200, for the owner only:
```json
{"choose": ["t1c", "t2"],
 "series": [{"number": 3, "description": "AX T1 POST", "modality": "MR", "images": 24, "date": "2026-12-20",
             "roles": ["t1c", "t2"], "problem": null, "has_preview": true}],
 "expires_at": "..."}
```
`choose` says which files are still open: one that held a single series is settled. `description` is null when there is none, or when it holds the
patient's name, an ID, the birth date or the accession number. `roles` is empty when the series cannot be chosen, and `problem` says why. At `expires_at`, 45 minutes
after the first upload, the upload is deleted (`failed`, `series_not_chosen`). 409 when the study is not waiting for a choice. At most 50 series
per upload (`too_many_series`).

### `GET /scans/{id}/series/{number}/preview`
The middle slice as a PNG of at most 160 pixels a side, made from the pixels only. 404 without one: a series that cannot be chosen, or an image
type that often has text burned in.

### `POST /scans/{id}/series`
Body: `{"t1c": 3, "t2": 4}`, with exactly the files that `choose` names. 202 `{"scan_id": "<uuid>", "status": "queued"}`. All other series, their keys and the
list are deleted in the same transaction. Audited as `scan.series_chosen` with counts only (`found`, `kept`, `deleted`). A refused choice deletes nothing:

| Status | When |
|---|---|
| 400 | A file missing or not asked for, or a series that is not offered for it |
| 404 | `Scan not found.` |
| 409 | `These two series are on different grids. Choose a T1C and T2 from the same examination.`; the same for different patients or examinations; the same series twice; not waiting for a choice |

### `GET /scans`
Your own scans, newest first. Not audited, like status checks. Query, all optional:
`status` (`active` = waiting for files or for a choice of series, waiting or being analysed, `done`, `failed`, `rejected`), `result` (a tumor label),
`uncertain=true`, `limit` (1 to 100, default 25), `after` (the `next` of the page before).

```json
{
  "scans": [{
    "id": "<uuid>", "status": "done", "upload_format": "png", "input_type": "2d_image",
    "result": {"label": "glioma", "confidence": 0.93, "uncertain": false, "checks_disagree": false},
    "analyzer": {"name": "mock-1", "mock": true},
    "report": "done", "created_at": "...", "finished_at": "..."
  }],
  "total": 42,
  "next": "<send as after, or null on the last page>"
}
```
`result` is null while the scan is running and when it was not accepted. `total` counts every scan that matches
the filters. A made-up `after` gives 400.

With `?patient_ids=true` (the History page only) each scan also has `"patient_id"`: the ID the clinician entered, or null. Never the name.
A page that shows at least one writes one audit entry (`patient.details_viewed`, D208). Without it `patient_id` is null and nothing is audited.

### `GET /scans/summary?since=<time with zone>`
`{"analysed_since": 7, "active": 1, "uncertain": 2, "to_review": 3, "approved": 4}`: your scans analysed since that time, running now, and
uncertain (of all time); your finished reports without and with a valid approval (of all time). The page sends the start of the month where the user is.

### `GET /scans/dashboard`
Your newest five scans and your newest finished 3D scan, which can be older than those five (D231).
```json
{"recent": [{"scan": {}, "patient": {"name": "Test Patient 001", "patient_id": "TEST-0001", "unreadable": false}}],
 "latest_3d": {"scan": {}, "patient": {"name": null, "patient_id": null, "unreadable": false}}}
```
`recent[].scan` is a row as in `GET /scans`, `latest_3d.scan` is the same as `GET /scans/{id}`; `latest_3d` is null without one. `unreadable` is true when the stored
details are damaged. An answer with at least one name or ID writes one audit entry (`patient.details_viewed`, `{"shown_in": "dashboard", "scans": 2}`), so ask once per page.

### `DELETE /scans/{id}`
Deletes one of your own scans for good, in any state: image, outline, result, report, patient details and keys (204). There is no
undo. 404 if it does not exist or is not yours. Audited as `scan.deleted`.

### `GET /scans/analyzer`
Signed in. 200, per kind of upload (D152):
```json
{"image_2d": {"name": "gate2-cls4-seg2d-crop-v1", "mock": false, "files": [], "gate": null},
 "volume_3d": {"name": "nnunet3d-cls3d-v1", "mock": false, "files": [], "gate": null,
               "segmentation": null, "volumes": null, "location_note": null, "outline_area_percent": null}}
```
The analyzer new uploads of each kind are analysed with, and whether it is a test model whose results mean nothing
medically. No page of the app asks for it since D218. `files` and `gate` are filled only on a result.

### `GET /scans/{id}`
200:
```json
{
  "id": "<uuid>", "status": "awaiting_files | choosing_series | queued | processing | done | failed | rejected",
  "upload_format": "dicom | dicom_zip | nifti | nifti_gz | png | jpeg  (a study: its T1C's)",
  "input_type": "3d_volume | 2d_image | null",
  "study": {"sequences": ["t1c", "t2"], "waiting_for": ["t2"], "wait_minutes": 30,
            "match_warning": "text to show when the files could not show they are one examination, or null",
            "t2_warning": "T2 is empty or missing; the outline may be less accurate., or null"}  (`sequences` is ["t1c"] for a study started without a T2; the whole object is null for a single upload),
  "burned_in_text_warning": "text to show, or null",
  "orientation_warning": "text to show, or null",
  "error": "text to show when failed or rejected, or null",
  "refusal": "not_brain_mri | skull_stripped, or null",
  "facts": "the facts card below, or null",
  "uncertain": "Uncertain — specialist review recommended, or null",
  "uncertain_reason": "why, when it is not a low confidence (D187), or null",
  "checks_disagree": {"headline": "Checks disagree: possible abnormal area. Specialist review required.",
                      "resembles": "Outline resembles: pituitary"}  (null unless the two checks of a 2D image disagree; shown instead of the type and its confidence, D191),
  "test_banner": "Test version — report checking is simulated, or null once the real checker runs",
  "analyzer": {"name": "mock-1", "mock": true},
  "report": "queued | processing | done | failed, or null when no report was asked for",
  "progress": "Checking the files | Segmenting: outlining the tumor | Classifying the tumor type | Measuring side, regions and volume, or null (only while processing)",
  "step": "checking_files | segmenting | classifying | measuring: the same as a code, or null (D218)",
  "disclaimer": "Decision support only. Not a diagnosis. Review by a qualified specialist is required.",
  "created_at": "...", "finished_at": "... or null"
}
```
Show `disclaimer` with every result, and the `uncertain` and `burned_in_text_warning` texts whenever
they are not null. `test_banner` goes on every result and report page. `refusal` is set when a scan was refused but can
still be looked at (`GET /scans/{id}/image`): no brain MRI confirmed (D156, also for 3D since D249), or a 2D image that is skull-stripped (D188; then `facts` and
`analyzer` are null). `orientation_warning` is set when the file does not record its orientation; then
show it as the reason, and never mark left, right or any other direction on the image (D104).
Polling is not written to the audit log.

`analyzer` is the model that made this result (null until there is one), not the one new uploads go
to; say that the result has no medical meaning while its `mock` is true (D95). For the real 2D models (D153, D157):
```json
{"name": "gate2-cls4-seg2d-crop-v1", "mock": false,
 "files": [{"model": "gate2-resnet18", "version": "v1", "file": "gate2_resnet18.zip", "sha256": "<64 hex>"}],
 "gate": {"probability": 0.9991, "threshold": 0.9976}, "outline_area_percent": 2.5}
```
`files` lists every model file with its SHA-256; `gate` is the gatekeeper's score and threshold, also on a scan it
refused. Both are empty or null for the mock and older results. `outline_area_percent` is the outlined share of the image (all
pieces; null without an outline, D186). Never show the scores or the names on a page: they belong in the audit log and the
export. cls4 only says "tumor" or "no tumor" since D185; its own guess of the type is not in this answer.

For the real 3D models (D178) `gate` is null (no image gate for 3D, D183) and three more fields are set. `setting` is A (2 folds, 3-axis
mirroring), B (left-right mirroring) or C (no mirroring); which one follows `INFERENCE_MIRRORING` (D241):
```json
{"segmentation": {"setting": "C", "description": "2 folds, no mirroring", "device": "cpu",
                  "note": "text to show when the GPU ran out of memory and the CPU ran the scan, or null"},
 "volumes": {"tumor_core_ml": 44.3, "whole_tumor_ml": 57.6},
 "location_note": "text to show when side and regions cannot be verified because the scan's position could not be matched to the brain atlas, or not exactly enough for this tumor (D240), or its T2 is empty or missing, or null"}
```
Real models of both kinds also give every class with its probability, most likely first, for the line "Most likely glioma
(62%); meningioma also possible (30%)." (D175, D179):
```json
{"classes": [{"label": "glioma", "probability": 0.62}, {"label": "meningioma", "probability": 0.30}], "calibrated": true}
```
`calibrated` is true for both classifiers (temperature scaling, D153, D180); false only for a 3D result from before D180. They are `[]` and
null when no classifier ran, for 2D also when no tumor was found or outlined. Do not show `name`, `files`, `segmentation` or `calibrated` on the result page (D179); they are
for the audit log and the export.

The facts card's `volume_ml` is the tumor core volume. A 3D study fails with `model_unavailable` when the 3D model
files are not set up or fail their checks; for a raw scan (skull still there) the brain mask model counts too (D239). It fails with
`not_enough_memory` when the server has too little free memory, before or during the analysis (D238) or while the files are read (D255; before that it was
reported as `too_large_to_process`, `unreadable` or `worker_failed`), and with `brain_not_found` when no plausible brain is found in a raw scan (D239).

A 2D upload fails with `The analysis model is not available on this server. Ask the administrator to check the model
files, then upload the scan again.` when the model files are missing or fail their checks (`model_unavailable`); never
with a made-up result.

`facts` is set when the status is `done`, and also when it is `rejected` because the scan is not a
brain MRI. Every key is always present (D69):
```json
{
  "input_type": "3d_volume",
  "is_brain_mri": true,
  "tumor_present": true,
  "tumor_type": {"label": "glioma", "confidence": 0.93, "uncertain": false},
  "hemisphere": "left",
  "regions": ["frontal lobe"],
  "volume_ml": 24.1,
  "mask_file": "masks/<uuid>.nii.gz"
}
```
| Case | Values |
|---|---|
| Labels | `glioma`, `meningioma`, `pituitary`, `no_tumor`; for a 2D image also `cannot_determine` |
| Hemisphere | `left`, `right`, `bilateral`, `midline`, `cannot_verify` |
| Regions | fixed list: `frontal lobe`, `parietal lobe`, `temporal lobe`, `occipital lobe`, `insula`, `basal ganglia`, `thalamus`, `corpus callosum`, `ventricles`, `brainstem`, `cerebellum`, `sellar region` |
| `uncertain` | true when `confidence` is below `UNCERTAIN_THRESHOLD` (default 0.70), also for `no_tumor`; always true for a 3D study with an empty or missing T2 (D184), and for a 2D image whose two checks disagree (D187) |
| 2D image (PNG or JPEG) | `hemisphere` is `cannot_verify`, `regions` is `[]` and `volume_ml` is null when there is a tumor; `mask_file` is the outline, null in results from before D185 |
| 2D image, tumor suspected but not outlined (D186) | `tumor_present` true, label `cannot_determine`, `confidence` null, `uncertain` true, `mask_file` null |
| 3D file without a recorded orientation (NIfTI, qform and sform codes both 0) | `hemisphere` is `cannot_verify` and `regions` is `[]` when there is a tumor; `volume_ml` stays (D104) |
| 3D study with an empty or missing T2 | `hemisphere` is `cannot_verify` and `regions` is `[]` when there is a tumor; `volume_ml` stays; `uncertain` is true (D184) |
| No tumor | `tumor_present` false, label `no_tumor`; `hemisphere`, `volume_ml`, `mask_file` null; `regions` `[]` |
| Not a brain MRI | status `rejected`, `error` says so; every key after `is_brain_mri` is null |
| Skull-stripped 2D image (D188) | status `rejected`, `error` says so; `facts` is null |

`mask_file` names the segmentation mask; it is not a URL or a path. Fetch the mask with
`GET /scans/{id}/mask`. The mask is a NIfTI-1 file (uint8; 0 and 1, from the real 3D models 1 tumor core and 2 edema) on exactly the grid of the stored image:
for a volume the same shape and orientation (RAS+); for a PNG/JPEG upload its axes are (row,
column, 1) of the stored PNG (D72). When the orientation is not recorded, and always for PNG/JPEG, the qform and sform
codes are 0, "not known" (D122). While `analyzer.mock` is true a result
shows the format, not a diagnosis (D71).

### `GET /scans/{id}/image`, `GET /scans/{id}/image/t2`, `GET /scans/{id}/mask`, `GET /scans/{id}/mesh` and `GET /scans/{id}/canonical`
The cleaned image, the tumor mask and the 3D view's model of one of your own finished scans (D95). The image is also served for a 2D scan
that was refused (`rejected`) as no brain MRI or as skull-stripped (`refusal`), so the user sees what was refused
(D156, D188); it never has a mask. 200 with the file itself:

| File | `Content-Type` | Format |
|---|---|---|
| Image, PNG or JPEG upload | `image/png` | greyscale PNG |
| Image, any other upload | `application/octet-stream` | NIfTI-1 `.nii.gz`, float32, RAS+ (also results of single DICOM slices from before D192) |
| T2 of a 3D study | `application/octet-stream` | NIfTI-1 `.nii.gz`, float32, on the grid of `/image` (the T1C) |
| Mask | `application/octet-stream` | NIfTI-1 `.nii.gz`, uint8, on the image's grid: 0 and 1; real 3D models 1 tumor core, 2 edema |
| 3D model of a 3D scan with a tumor (D217) | `application/octet-stream` | gzip; surfaces of core, whole tumor and head in mm (`backend/app/services/mesh.py`) |
| 2D image as the models saw it (D258), only with `ROBUST_2D_PREPROCESS=on` | `image/png` | greyscale PNG; also for a refused 2D scan. The report trail's `facts.image_note` says what was changed, and is null without this file |

`Content-Length` is the file's real size. There is no `Content-Encoding`: the page unpacks the gzip
itself. If the connection breaks off before that size, the file is incomplete: show an error.

| Status | When |
|---|---|
| 404 | `Scan not found.` (missing, or not yours); `There is no T2 image for this scan.` (not a 3D study, or not finished); `There is no image for this scan.` (not finished, failed, or rejected for another reason than D156); `There is no tumor outline for this scan.` (no tumor found); `There is no 3D model for this scan.` (2D, no tumor, or analysed before D217 and `build-meshes` was not run); `There is no converted image for this scan.` (3D, or analysed as uploaded) |
| 429 | More than 300 files an hour per account (`Retry-After`) |
| 500 | The stored file is missing or failed its integrity check |

The raw upload is never served. Every file sent is in the audit log (`scan.file_viewed`).

## Patient details (signed in; CSRF header on PUT and DELETE)

Who the patient is, for the header of the report (D207). Sent on their own after the scan was accepted, never with the file. No AI step gets
them. Only your own scans: another user's answers 404 `Scan not found.` Works in every state of the scan.

### `GET /scans/{id}/patient-details`
200 with all seven fields; each is null when it was not entered. Audited as `patient.details_viewed` when there are any.
```json
{"name": "Test Patient 001", "patient_id": "TEST-0001", "age": 45, "sex": "female | male | other",
 "referring_doctor": "Dr. Example", "indication": "Headache for three weeks.", "exam_date": "2026-12-20"}
```
500 `The stored patient details could not be read. Enter them again.` when they are damaged; a PUT repairs that.

### `PUT /scans/{id}/patient-details`
The same fields as the body, all optional. Replaces everything: a field that is left out is emptied, and with every field empty nothing is kept.
200 with what was stored (spaces tidied). Audited as `patient.details_added` or `patient.details_changed`, with the names of the fields only.

| Field | Allowed |
|---|---|
| `name`, `referring_doctor` | up to 120 characters |
| `patient_id` | up to 64 characters |
| `age` | whole years, 0 to 130 |
| `sex` | `female`, `male`, `other` |
| `indication` | up to 500 characters, one line |
| `exam_date` | `YYYY-MM-DD` |

Text: only letters the PDF can print (Latin with accents, Greek, Cyrillic) and no control characters (D210).
422 `{"detail": [{"loc": ["body", "age"], "msg": "..."}]}` names the field and what is allowed, and never repeats what was sent.
429 after 120 changes an hour per account.

### `DELETE /scans/{id}/patient-details`
204, also when there are none. The scan and its report stay. Audited as `patient.details_deleted`.

## Reports (signed in; CSRF header on POST) — M6

One report per result, written by the worker in the background from the facts card. Only your own:
another user's scan answers 404 `Scan not found.`

### The report format
What every report writer returns (D106). These four
keys, and the two of D165 (`background`, `source_details`), which may be left out and are then empty; anything else
is refused and nothing is kept:
```json
{
  "findings": ["A tumor is outlined in the left hemisphere.", "It involves the frontal lobe."],
  "impression": ["The result suggests a glioma.", "Review by a qualified specialist is required."],
  "sources": ["<chunk id>"],
  "model": "<name>",
  "background": [{"text": "Typically, gliomas show heterogeneous enhancement.", "source": "<chunk id>"}],
  "source_details": [{"id": "<chunk id>", "title": "<paper title>", "year": 2023, "page": 4}]
}
```
| Key | Rules |
|---|---|
| `findings` | 1 to 30 items |
| `impression` | 1 to 10 items |
| each item | **one sentence**, 1 to 500 characters, no line breaks, control characters or outer spaces. A second sentence in the same item (`.`, `!` or `?`, a space, a capital letter) is refused |
| `sources` | 0 to 50 ids of the retrieved text chunks; letters, digits and `. _ : / # -`, up to 128 characters. The mock gives `[]` |
| `model` | the writer's own registered name, up to 64 characters |
| `background` | 0 to 2 general sentences from the reference library (D165), each `{"text": one sentence, "source": chunk id}`. They get no status and are shown as "Background from the reference library" under the Impression |
| `source_details` | where listed sources come from: `{"id", "title" (1 to 300 characters, plain text), "year" (1900 to 2100), "page" (1 or more)}`. Each id must be in `sources` and appear once; every background sentence's `source` must have an entry |

Rules for the text:
- Regions are named as in the fixed list of `GET /scans/{id}` above. The list and the words the check looks for are
  `Region` and `REGION_WORDS` in `backend/app/inference/contract.py`, and nowhere else (D108).
- When `hemisphere` is `cannot_verify`, a sentence with left, right, bilateral, midline or a region is refused, also
  in a sentence such as "left or right cannot be verified". Write "side" and "region".
- Do not name an MRI sequence (T1, T2, FLAIR, contrast): nobody has said which one the scan is (D94).
- The text is untrusted and always shown as plain text.
- A background sentence names no side, hemisphere, lobe or region at all, in any use (D165): the claim extractor and a
  word check (`names_place_word` in `backend/app/reports/claims.py`) refuse it. A report without a tumor has no
  background.

**Checking a file before plugging a writer in.** The same rules are a JSON Schema,
`backend/app/reports/report.schema.json`. Copy it and `check_report.py` (same folder) anywhere, then:
```
pip install jsonschema
python check_report.py my_report.json
```
It prints `valid`, or every problem with its place (`$.findings[0]: one sentence per item: ...`). Exit code 0 valid, 1 not
valid, 2 not readable. From `backend/` in this repository: `uv run python -m app.reports.check_report my_report.json`.
"Valid" is about the format only. The app also refuses a side or region when `hemisphere` is `cannot_verify`, and a `model`
that is not the writer's own name, because those depend on the scan and the writer.

A writer implements `ReportWriter` and a checker `ReportChecker` (`backend/app/reports/interfaces.py`), and is listed in
`backend/app/reports/registry.py`.

### `POST /scans/{id}/report`
No body. 202 `{"status": "queued"}`; then poll `GET /scans/{id}/report`. Asking again never makes a second report: it
answers with the present status, and starts over only after `failed`.

| Status | When |
|---|---|
| 404 | `Scan not found.` (missing, or not yours) |
| 409 | `There is no result to write a report about.` (not finished, failed or rejected) |
| 429 | More than 20 requests an hour per account (`Retry-After`) |

### `GET /scans/{id}/report`
Optional `?tz=Asia/Karachi`: the time zone (IANA name, at most 64 characters) for the dates written in words. Missing or unknown:
UTC. The text always says which: `Analysed on 25 December 2026, 14:05 (UTC+05:00).` (D190). The same for the PDF.

200:
```json
{
  "status": "queued | processing | done | failed",
  "step": "writing | checking, or null (only while processing, D218)",
  "error": "text to show when failed, or null",
  "report": {"findings": [], "impression": [], "sources": [], "model": "rag-report-1",
             "background": [], "source_details": []},
  "checks": {
    "findings": [{
      "status": "verified",
      "evidence": "The tumor outline is in: left hemisphere.",
      "claims": [{"type": "location", "side": "left", "region": null, "value_ml": null,
                  "max_diameter_mm": null, "polarity": "affirmed", "certainty": "definite",
                  "start": 27, "end": 42, "status": "verified"}]
    }],
    "impression": [{"status": "no_location_claim", "evidence": "...", "claims": []}]
  },
  "shown": {
    "findings": [{"status": "contradicted", "label": "Location contradicted",
                  "reason": "The outline is mostly in the left hemisphere (97%).", "claims": []}],
    "impression": [{"status": "no_location_claim", "label": "–", "reason": null, "claims": []}]
  },
  "writer": {"name": "rag-report-1", "mock": false},
  "checker": {"name": "cgvm-1", "mock": false},
  "checker_notice": "Checked by the earlier test checker., or null",
  "contradicted": "1 sentence in this report is contradicted by the tumor outline, or null",
  "test_fault": "text to show, or null",
  "fallback": "text to show, or null",
  "analyzer": {"name": "mock-1", "mock": true},
  "test_model": "which parts of the content a test model made (no names), or null when none",
  "test_banner": "Test version — report checking is simulated, or null once the real checker runs",
  "document": {
    "header": [{"label": "Patient name", "value": "Not provided", "missing": true}, ..., {"label": "Report date", "value": "25 December 2026, 14:05 (UTC+05:00)", "missing": false}],
    "examination": "MRI brain, 3D: post-contrast T1 (T1C) and T2",
    "technique": ["The post-contrast T1 (T1C) and T2 volumes were analysed together.", "The sequences are as labelled at upload."],
    "indication": "Not provided",
    "findings": [{"text": "A tumor is outlined in the left hemisphere.", "check": {"status": "verified", ...}}],
    "impression": [..., {"text": "Specialist review recommended.", "check": null}],
    "limitations": ["This is an AI-generated draft for decision support."]
  },
  "t2_warning": "T2 is empty or missing; the outline may be less accurate., or null",
  "uncertain": "Uncertain — specialist review recommended, or null",
  "uncertain_reason": "why, when it is not a low confidence (D187), or null",
  "checks_disagree": {"headline": "Checks disagree: possible abnormal area. Specialist review required.",
                      "resembles": "Outline resembles: pituitary"}  (null unless the two checks of a 2D image disagree; shown instead of the type and its confidence, D191),
  "verified_note": "A green mark means ... It does not mean that the finding, or the outline itself, is correct. A dash marks ...",
  "disclaimer": "...",
  "created_at": "...", "finished_at": "... or null"
}
```
`document` is the report as the page and the PDF show it, in this order (D205). The patient details are put into its header and `indication` only
here, when it is shown (D207); "Could not be read" when they are damaged. In it, `check` null marks a line of the app that is not checked.
`report` is what is stored: its background and sources are not shown, and its own closing sentence is replaced by the fixed one (D206).
`report`, `checks`, `shown`, `document`, `writer` and `checker` are null until the status is `done`. `checks` (what the checker stored) and
`shown` (the words for the page, the same as in the PDF, D201) have one entry per sentence, in the same order. `reason` is set
only for contradicted and cannot verify; `claims` in `shown` has ready-made lines, only when such a sentence holds several claims. The
language model's raw draft (D200) is not in this answer. Show every text that is not null, and `disclaimer` always; `verified_note` when
any sentence has a status other than `no_location_claim` (D236).
For a 2D image `document` has one fixed note at the end of `findings` instead of the stored sentences about side, region and volume, and two full stops at the end of a
sentence are shown as one. An approved report keeps the wording it was approved with (D236).

The status is about the claims of a sentence only: side and region, volume, size and midline crossing. With several claims
the worst one wins: contradicted, then cannot verify, then verified (D115).

`claims` lists what the claim extractor (`backend/app/reports/claims.py`, D131) found in the sentence, each with its own
status. `start` and `end` are character offsets: `sentence.slice(start, end)` is the words it was read from.

| Claim field | Values |
|---|---|
| `type` | `location` (side and/or region), `volume` (`value_ml`), `size` (`max_diameter_mm`, the largest dimension), `midline_crossing` |
| `side` | `left`, `right`, `bilateral`, `midline` or null; only paired with a region named in the same phrase |
| `region` | one of the 12 regions of the facts card, or null |
| `polarity` | `affirmed`, or `negated` ("no extension into the insula"); read from the claim's own phrase only |
| `certainty` | `definite`, or `hedged` ("possible involvement of"); "approximately" is not a hedge |

New reports are checked by `cgvm-1` on the stored outline (rules: D144, D197 to D199); each claim then has an `evidence` object with the
numbers. Reports checked by the earlier test checker (`mock-check-1`, against the facts card, D133) keep their result, have
`evidence` null, and set `checker_notice` and `test_banner`. Reports written before claims were stored have `"claims": []`.

| Check status | Label | Meaning |
|---|---|---|
| `verified` | by kind of claim: Location verified; Matches the measured volume; Matches the measured size; Matches the outline (midline) (green mark) | every claim matches the tumor outline. Says nothing about the rest of the sentence |
| `contradicted` | Location contradicted; Does not match the measured volume (measured X mL); Does not match the measured size (measured X mm); Contradicted by the outline (red, highlighted) | the outline shows something else, or exactly what a negated claim denies |
| `cannot_verify` | Cannot verify (grey, highlighted) | there is a claim that cannot be decided: a 2D image, no recorded orientation, no usable T2, not on the atlas grid (places only), no outline, or too close to call |
| `no_location_claim` | a plain dash, no colour | no claim at all, such as the tumor type, a midline shift or "Review by a qualified specialist is required." |

`test_fault` is set when the mock writer named the wrong side on purpose (about 1 in 4 results with a left or right
side, always the same ones). It is not a real error, and must not be counted as one (D109).

`fallback` is set when the local language model could not write the report (not reachable, an invalid reply twice, a
report the app refused, or the reference library missing or not matching) and the fixed sentences of the mock writer were
used instead, never with the deliberate mistake (D163, D165). The stored report keeps the reason and the writer details
(language model, embedding model, prompt fingerprint, seed); `test_model` then does not name the report text.

`document` has the clinician's edits (D212); `report`, `checks` and `shown` stay the AI's own text. Each sentence there has `place`
(`{"section", "index"}`, its place in the stored report; null for a fixed line) and `edited`. `type_line` is set for an uncertain result with calibrated
percentages: best guess and runner-up, ending with the words of `uncertain` (D215); show it instead of `uncertain`.
`draft_banner` is the line to show at the top until the report is approved, null afterwards (D246).
`review` (null until done): `status` ("AI draft, not yet reviewed" or "Reviewed and approved by <name> on <date>"), `approved`, `changed` (sentences),
`can_review`, `needs_patient_details` (no name or no patient ID: an approval is refused, D224), `version` (send it back with an edit or approval), `suggested_name`, `removed` (`[{"section", "index", "text"}]`).

404 `There is no report for this scan.` when none was asked for; 500 when the stored file is damaged. Reading a finished
report is in the audit log (`report.viewed`); polling an unfinished one is not.

### `GET /scans/{id}/report/trail`
How a finished report was made (D211), only for the owner of the scan with the clinician role. Takes `?tz=`. Six parts: `facts`, `passages`, `draft`,
`safety_filter`, `check`, `final` (fields: `backend/app/schemas/trail.py`). Every text is ready to show and names no model or tool. A `note` says why a
part is empty, for example "Not recorded for reports made before 25 December 2026." For a report with fixed sentences `passages`, `draft` and `safety_filter` have the same `note`,
which starts with "Written from fixed sentences" and says why; the page shows it once (D236). In `check`, `atlas_labels` are the values of the named place in the
region map. Audited as `report.viewed`. No patient details. 403 for other roles, 404, 409 `The report is not finished.`, 500 as above.

### `GET /scans/atlas-regions`
The region map (NIfTI, .nii.gz, SRI24 space, CC BY-SA), the same for every scan. Clinician role.

### `POST /scans/{id}/report/edits`
Body: `{"section": "findings | impression", "index", "text", "version", "confirm": false}`. Changes one sentence; `text` null removes it. The new sentence goes
through the location and size check first. 200 `{"saved", "warnings"}`: with a warning and `confirm` false nothing is saved; send the same again with
`confirm` true to save anyway. Saving ends an approval. The AI's text is never changed (D212). Audited as `report.edited`.

| Status | Detail |
|---|---|
| 404 | `Scan not found.`; `There is no report for this scan.`; `There is no such sentence in this report.` |
| 409 | `The report changed in another window. Reload the page.`; `Findings and impression each keep at least one sentence.`; not finished |
| 422 | `text` is not one printable sentence of at most 500 characters (the value is never repeated); `The sentence was not changed.` |
| 429 | over 300 edits an hour per account |

### `POST /scans/{id}/report/approval`
Body: `{"name", "version", "confirm": false}`. 200 `{"approved", "warnings"}`. Approves the report as it was shown (D213); again changes nothing. When an edit contradicts the analysis
on whether there is a tumor or on its type, `approved` is false and nothing happens until the same request comes with `confirm` true (D247). If the clinician goes back instead, send
`POST /scans/{id}/report/approval/went-back` with `{"version"}` (204). Both answers are in the Report trail (`final.approval_warnings`), and audited as `report.approval_warning`. 409 when it changed since. An edit or a change of the
patient details ends the approval. Audited as `report.approved`; its end as `report.approval_removed` with `because`. 429 over 60 an hour.
409 `Add the patient's name and ID before approving.` while either is missing or cannot be read (D224).

### `GET /scans/{id}/report/pdf`
200 `application/pdf`, as an attachment named `neuroscanai-report-<first 8 characters of the scan id>.pdf`. Made for each
request, never stored. Takes `?tz=` like the report. The disclaimer, `test_banner` and `test_model` are on every page; `uncertain` with
its reason, a count of contradicted sentences,
`test_fault`, `fallback`, `t2_warning` at the top; then the sections of `document`. Every sentence is kept, with its label, and its reason when it is contradicted or cannot be verified. No patient name, no
account, no scan image (D112). Until the report is approved, every page is marked as a draft (D246). Each download is in the audit log (`report.downloaded`, with `draft`).

| Status | When |
|---|---|
| 404 | `Scan not found.` (missing, or not yours); `There is no report for this scan.` |
| 409 | `The report is not finished.` (queued, processing or failed) |
| 429 | More than 60 downloads an hour per account (`Retry-After`) |
| 500 | The stored report is damaged |

## Research (researchers and admins)

### `GET /evaluations`

The models the app runs and their test results (D128, D219, D220), from `docs/benchmarks/current_models.json` (setting `BENCHMARKS_FILE`),
for the Research page. Not under `/research`, which is the page; Caddy sends `/evaluations` to the API. The file is read and checked on every
request. Any of these refuses the whole file: unknown fields or metrics, a share outside 0 to 1, a count that does not fit its share, class
counts that do not add up to `n_cases`, a date in the future, a result without its card, data or source, a checksum that is not SHA-256.

`200`: `{"available", "title", "label", "recorded_on", "metric_definitions", "cards": [...], "results": [...]}`.
- A card is one model or rule set: `id, name, model, does, trained_on, used_for, temperature, model_files` (file and SHA-256; empty for rules and the
  language model).
- A result: `id, card, test, data, n_cases, unit, n_per_class, metrics, evaluated_on, source, in_app`. `metrics` maps a name to
  `{"value", "count", "total"}`. `evaluated_on` is null when the run did not record it. `in_app` is false for a comparison.
- No file: `available` is false and the lists are empty.

| Status | Meaning |
|---|---|
| 401 | Not signed in |
| 403 | The account is a clinician's |
| 500 | `The evaluation results could not be read. The file failed its check.` (the reason is in the API's log) |

## Owner command line (no endpoint)

From `backend/`: `uv run python -m app.cli set-role --email ... --role admin|clinician|researcher`
(admin only for a confirmed account with 2FA on) and `uv run python -m app.cli reset-2fa --email ...`
(someone lost their phone and recovery codes; check who is asking first). Both are audited and email
the account owner.

### `GET /health`
200 `{"status": "ok"}`.

## Security headers on every response

`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
`Cache-Control: no-store`, `Cross-Origin-Opener-Policy: same-origin`,
`Cross-Origin-Resource-Policy: same-site`, and `Content-Security-Policy: default-src 'none'; ...`
(not on `/docs`). No `Server` or `Via` header. HSTS will be set in production, not on localhost (D35).
