# Security review (M8)

Date: 2026-12-29. Branch `m8-security`. Checked by Claude Code for the owner, against every section of `docs/SECURITY.md`.

**In simple words:** every rule in SECURITY.md was compared with the code and its tests. Seven gaps were found and fixed. What is left is listed under "Open points"; none of it lets one user see
another user's data. This is a review by the people who build the app, not an outside penetration test.

"Pass" means: the code does it, and a test or a check on the running app shows it. Test files are in `backend/tests/` unless another folder is named.

## What was found and fixed in this branch

| # | Found | Fixed |
|---|---|---|
| 1 | Requests other than uploads had no size limit. Anybody could send gigabytes to `/auth/login`, and the server would keep it in memory | Limit of 1 MB: `backend/app/api/body_limit.py` (D254) |
| 2 | The API's access log held what follows the "?" of an address: Google's one-time code, and the email address an admin searches for | Left out: `backend/app/core/access_log.py` (D254) |
| 3 | A database error in the log could print the values of the statement | `hide_parameters` in `backend/app/db/session.py` (D254) |
| 4 | HSTS (always use HTTPS) was sent nowhere, and a comment said that Caddy sends it | Sent when `APP_ENV=production`: `backend/app/api/security_headers.py` (D254) |
| 5 | Deleting the newest audit entries, or writing the whole log anew, was not noticed | Signed newest entry: `backend/app/services/audit_head.py` (D253) |
| 6 | Forms had no `method`: Enter pressed before the page's script had loaded put the password into the address, and so into the browser's history (found by ZAP) | `method="post"` on every form; `frontend/lib/security/forms.test.ts` (D254) |
| 7 | SECURITY.md said a script to change the master key is included. There is none | Text corrected; the script is later work |

## Section by section

### 1. Passwords and accounts

| Rule | Result | Evidence |
|---|---|---|
| Argon2id, at least 12 characters, common passwords refused | Pass | `app/core/passwords.py:18`, `:35`; `test_passwords.py` |
| Sign-in is rate limited: 50 per address and 20 per email in 15 minutes | Pass | `app/api/auth.py:63`; `test_login.py::test_login_is_rate_limited_per_ip`, `..._per_email` |
| Wait after 5 failures, lock after 10 for 15, 30, then 60 minutes, email to the owner | Pass | `app/services/accounts.py:220`; `test_login.py::test_delay_after_5_failures_and_lock_after_10`, `test_lock_schedule` |
| The lock also holds for a right password, and for unknown addresses the same way | Pass | `test_login.py::test_locked_account_refuses_even_the_right_password`, `test_unknown_email_behaves_exactly_like_a_real_account` |
| Reset link: random, stored as a hash, works once, 30 minutes | Pass | `app/services/password_reset.py:38`, `:107`; `test_password_reset.py::test_expired_link_is_refused`, `test_link_works_only_once` |
| A reset ends every session | Pass | `test_password_reset.py::test_reset_signs_out_every_session` |
| Replies never say whether an address has an account | Pass | `test_register_and_verify.py`, `test_password_reset.py::test_same_reply_whether_or_not_the_email_exists` |

### 2. Two-factor authentication

| Rule | Result | Evidence |
|---|---|---|
| Authenticator app, confirmed with a code; a code works once; recovery codes stored as hashes | Pass | `test_two_factor_api.py` (`test_same_code_cannot_be_used_twice`, `test_recovery_code_signs_in_once`) |
| Wrong codes count toward the lock; 5 end the attempt | Pass | `test_two_factor_api.py::test_wrong_codes_count_toward_the_lockout`, `test_five_wrong_codes_end_the_challenge` |
| Admins: no admin page or API without it (D250) | Pass | `app/core/permissions.py:87`; `test_admin_api.py::test_an_admin_whose_two_factor_is_off_is_refused_everywhere` |
| Remembered device: skips the code only, 30 days, never for admins, forgotten as listed in D252 | Pass | `app/services/trusted_devices.py`; `test_trusted_devices.py` |

### 3. Sign in with Google

| Rule | Result | Evidence |
|---|---|---|
| PKCE, state, nonce; signature, issuer, audience and expiry of the ID token checked | Pass | `app/core/google_oidc.py`; `test_google_sign_in.py::test_bad_id_tokens_are_refused`, `test_state_works_once` |
| Linked only with a verified email and the account's password; two-factor still applies | Pass | `test_google_sign_in.py::test_unverified_google_email_is_refused`, `test_2fa_still_applies_after_google` |
| Tried against the real Google | **Not checked here** | The tests use a stand-in for Google. The owner tries it in a browser |

### 4. Sessions and cookies

| Rule | Result | Evidence |
|---|---|---|
| Access token 15 minutes, refresh token 7 days, a session at most 30 days | Pass | `app/core/tokens.py`, `app/services/sessions.py:36`; `test_sessions.py` |
| Signed out after 30 minutes without activity; 32 on the server (D251) | Pass | `test_sessions.py::test_a_session_ends_on_the_server_without_activity`; `frontend/lib/session/idle.test.tsx`; `frontend/e2e/app/idle.spec.ts` |
| Session cookies HttpOnly, Secure, SameSite=Strict | Pass | `app/api/cookies.py:44`; `test_sessions.py::test_login_sets_safe_cookies` |
| Two cookies are SameSite=Lax: the one for Google's answer and the remembered device | Pass, on purpose | Google sends the browser back from another site. Neither signs anybody in by itself (D252) |
| The CSRF cookie can be read by the page | Pass, on purpose | The page repeats it in a header (`app/api/csrf.py`); it is signed; `test_tokens.py` |
| A stolen, already used refresh token ends the session | Pass | `test_sessions.py::test_reusing_an_old_refresh_token_ends_the_whole_session` |

### 5. Access control

| Rule | Result | Evidence |
|---|---|---|
| Two accounts: the second one tries **every** route of the first one's scan (view, images, outline, 3D model, report, PDF, trail, edits, approval, patient details, series, delete) and gets the same 404 as for a scan that does not exist | Pass | `test_security_review.py::test_another_users_scan_looks_missing_on_every_route` (21 routes, read from the app, so a new one is tested too) |
| Lists, counts and the dashboard never show another user's scan | Pass | `test_security_review.py::test_another_users_scan_is_in_no_list_of_mine` |
| Admin routes refuse clinicians and researchers | Pass | `test_security_review.py::test_admin_routes_refuse_everybody_else` (5 routes, both roles) |
| Everything except 16 named public routes needs a session | Pass | `test_security_review.py::test_everything_else_needs_a_session` |
| Roles are checked in one place; an unknown action is refused | Pass | `app/core/permissions.py:78`; `test_permissions.py::test_no_role_checks_outside_the_permission_module` |

### 6. Injection and input

| Rule | Result | Evidence |
|---|---|---|
| No SQL built from text | Pass | Bandit and Semgrep; `test_security_review.py::test_sql_in_a_field_is_only_text` |
| Unknown fields refused, lengths limited | Pass | `StrictModel` in `app/schemas/`; `test_two_factor_api.py::test_unknown_fields_and_bad_codes_are_refused` |
| No shell, no `eval`, nothing from an upload unpickled | Pass | Searched `backend/app`: none. Model files are loaded only after their SHA-256 matches |

### 7. Browser protection

| Rule | Result | Evidence |
|---|---|---|
| Strict Content-Security-Policy with a new nonce per page; `frame-ancestors 'none'` and X-Frame-Options DENY | Pass | `frontend/lib/security/headers.ts:18`, `:33`, `:52`; `frontend/lib/security/headers.test.ts`; seen on the running app |
| Style attributes are allowed (`style-src-attr 'unsafe-inline'`) | Pass, known limit | They cannot run code (D76) |
| nosniff, Referrer-Policy, Permissions-Policy | Pass | Seen on the running app |
| HSTS | Pass in production; **off on localhost on purpose** | `test_security_review.py::test_https_is_enforced_in_production_only` |
| CORS allows only the frontend | Pass | `app/main.py:96`; `test_health.py::test_cors_allows_only_frontend_origin`; seen on the running app |
| No `dangerouslySetInnerHTML` | Pass | Searched `frontend/`: none |

### 8. Uploads

| Rule | Result | Evidence |
|---|---|---|
| Type from the first bytes, not the name | Pass | `test_file_types.py`; `test_uploads_api.py::test_a_scan_disguised_by_its_name_is_still_judged_by_its_bytes` |
| 20 MB for 2D, 500 MB for 3D, stopped while it arrives | Pass | `app/services/uploads.py:60`; `test_uploads_api.py::test_2d_image_over_its_limit_is_cut_off_while_streaming`, `test_3d_file_over_its_limit_is_refused` |
| Zip bombs: 2,000 files, 1 GB unpacked, 100:1 | Pass | `app/worker/parsing/archives.py:51`; `test_parsing.py::test_zip_bomb_is_refused_by_ratio`, `test_entry_bigger_than_its_header_says_is_refused`, `test_gzip_limits` |
| `../`, absolute paths, links, passwords and archives inside archives | Pass | `app/worker/parsing/archives.py:30`; `test_parsing.py::test_path_tricks_are_refused`, `test_links_password_entries_and_nested_archives_are_refused` |
| Read in a separate process without secrets and with a time limit | Pass | `test_sandbox.py::test_child_environment_holds_no_secrets`, `test_child_is_killed_at_the_time_limit` |
| Memory limit of that process | **Linux only** | See open point 2 |
| DICOM de-identification | Pass | Only pixels and geometry are kept (`app/worker/parsing/dicom.py:1`); `test_parsing.py::test_dicom_series_becomes_one_clean_volume_in_the_right_order`, `test_single_dicom_file_is_a_2d_image_without_identifying_data`, `test_compressed_dicom.py::test_a_compressed_series_is_de_identified_like_any_other` |
| Text burned into the picture | Warning only | The tags are read, not the pixels: a name drawn into the image stays |

### 9. Encryption

| Rule | Result | Evidence |
|---|---|---|
| TLS 1.2 or higher | Pass | `caddy/Caddyfile`; TLS 1.1 was refused by the running app |
| Files encrypted with AES-256-GCM, one key per file, wrapped by the master key | Pass | `app/core/file_crypto.py:45`; `test_file_crypto.py`, `test_storage.py::test_file_is_named_by_id_and_holds_no_plaintext` |
| Patient details, reports, edits, photo and authenticator secrets encrypted | Pass | `test_patient_details_api.py::test_nothing_is_readable_in_the_database`, `test_reports_api.py::test_the_report_is_encrypted_on_disk`, `test_profile_photo_api.py::test_it_is_encrypted_and_bound_to_its_user`, `test_crypto.py` |
| A script to change the master key | **Does not exist** | Open point 1 |

### 10. Denial of service

| Rule | Result | Evidence |
|---|---|---|
| Rate limits on sign-in, sign-up, reset, upload, reports, downloads, export | Pass | `test_rate_limit.py`, `test_uploads_api.py::test_uploads_are_rate_limited_per_account`, `test_reports_api.py::test_reports_are_limited_per_account` |
| If Redis is down, sign-in is refused instead of unlimited | Pass | `test_rate_limit.py::test_unreachable_redis_refuses_instead_of_allowing` |
| Size limit on every request | Pass, after fix 1 | `test_security_review.py::test_a_huge_body_is_refused_before_it_is_kept` |
| At most two waiting or running scans per user | Pass | `test_uploads_api.py::test_at_most_two_scans_waiting_or_running_per_user` |

### 11. Privacy

| Rule | Result | Evidence |
|---|---|---|
| Consent at sign-up | Pass | `test_register_and_verify.py::test_consent_is_required` |
| Export and delete everything, with the password again | Pass | `test_data_export_api.py`, `test_account_deletion_api.py`, `test_whole_scan_deletion.py` (they fail when a new table is forgotten) |
| No AI step gets patient details | Pass | `test_patient_privacy.py::test_the_ai_never_gets_the_patient_details` |

### 12. Audit log and other logs

| Rule | Result | Evidence |
|---|---|---|
| Entries form a chain; changes show | Pass | `test_audit_log.py`, `test_admin_api.py::test_verify_finds_a_changed_entry` |
| Deleted newest entries and a log written anew show | Pass, with the limits in D253 | `test_audit_head.py`; `uv run python -m app.cli audit-verify` |
| No passwords, codes, links, cookies or keys in the logs | Pass, after fixes 2 and 3 | `test_security_review.py::test_nothing_secret_in_the_logs`, `test_the_access_log_has_no_queries`; `test_patient_privacy.py::test_a_failed_step_does_not_log_them` |

### 13. Language model

| Rule | Result | Evidence |
|---|---|---|
| Local only: another address is refused at start | Pass | `app/core/config.py` (`_local_ollama_only`); `test_rag_llm.py` |
| It gets the facts card and library text, nothing typed by a user | Pass | `test_patient_privacy.py` |

### 14. Supply chain

| Rule | Result | Evidence |
|---|---|---|
| Lock files, Dependabot, actions pinned to a commit | Pass | `backend/uv.lock`, `frontend/package-lock.json`, `.github/` |
| No known vulnerable packages | **One open** | Open point 3 |
| Branch protection on `main` | **Not on** | Open point 4 |

## Scanners

Same rule sets and settings as in CI (`.github/workflows/ci.yml`).

| Tool | Checked | Result |
|---|---|---|
| Bandit | `backend/app` | Nothing found |
| Semgrep 1.189.0 (default, OWASP top ten, Python, TypeScript, React) | Tracked files without `ml/training`; two rules ran out of time on two test files | One finding, a speed hint in new code, fixed. Second run: nothing found |
| pip-audit | Every locked Python package | One: Pillow CVE-2026-137940, no fixed version (open point 3) |
| npm audit | Every locked npm package | Nothing found |
| gitleaks | The whole git history, 219 commits | No secrets |
| OWASP ZAP 2.17.1, passive | The running app through Caddy: signed out (72 addresses) and signed in as a clinician (64) | No high risk; see below |

ZAP ran the steps of its baseline scan (crawl and passive rules, no attacks) from the small "bare" image, against a throwaway database with made-up accounts, with the production build of the pages. What it reported:

| Alert | Risk | Judgement |
|---|---|---|
| Sensitive information in the address | Information | Real. Fixed (number 6 above); gone in the second scan |
| Absence of anti-CSRF tokens in forms | Medium, low confidence | False alarm, new since the fix. The page's script sends the token in a header; the API refuses every POST without it, and a page does nothing with a POST |
| HSTS not set | Low | On purpose on localhost; sent in production |
| Cookie without HttpOnly (`__Host-ns_csrf`) | Low | On purpose: the page has to read it (section 4) |
| Login form found, session cookies found, modern web application, cache headers | Information | Nothing to do; replies of the API are `no-store` |

**Not done:** an active ZAP scan (real attacks), a test by somebody outside the team, and scans with an upload or a finished result in the account.

## Open points (not fixed here)

1. **Changing the master key** has no script. If the key leaks, stored files cannot be moved to a new one. Later work; a mistake in such a script would make every scan unreadable.
2. **No memory limit for the file reader on Windows** (D54). A harmful file could use up the laptop's memory until the time limit (30 s for 2D, 180 s for 3D). Size and pixel limits apply before that. Solved by running the worker
   in a Linux container (later work).
3. **Pillow CVE-2026-137940**: the newest version has it and no fixed one exists (D160). Images are opened in the separate process without secrets.
4. **Branch protection** on GitHub waits for the owner (GitHub Pro).
5. **Pull request #46** (package updates) is postponed until after the FYP, because it changes the model libraries. `torch`, `nnunetv2` and `SimpleITK` stay as they are.
6. **Anyone can sign up as a clinician**, so the role is not proof of being one. Users see only their own scans. Account tiers are later work.
7. **Two-factor is not required for clinicians** (owner's decision for the open house, D250).
8. **One laptop holds everything**: the key, the database and the signed audit entry. Somebody with full access to the laptop is not stopped by any of this.
