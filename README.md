# NeuroScanAI

Brain tumor MRI analysis with classification, segmentation, local-LLM reporting and report verification.
Final year project, BSCS, University of Central Punjab (group S26CS005).

See `CLAUDE.md` for the project brief, and `docs/SECURITY.md` and `docs/DESIGN.md` for the rules.
Choices and their reasons are logged in `docs/decisions.md`.

## Folders

| Folder | What is in it |
|---|---|
| `backend/` | FastAPI API, database models, background workers, tests |
| `frontend/` | Next.js web app |
| `ml/` | Training scripts, evaluation scripts and result files of the models |
| `docs/` | Rules, decisions, security report |
| `.github/` | CI checks and Dependabot |

## What you need installed

| Software | Check with |
|---|---|
| Git | `git --version` |
| Docker Desktop (WSL 2 backend on Windows) | `docker --version` |
| Node.js 22 LTS | `node --version` |
| Python 3.11 | `py -3.11 --version` (Windows) or `python3.11 --version` |
| uv | `uv --version` |

## First-time setup

```
# 1. Settings: copy the template, then change every "change-me" value in .env
copy .env.example .env            # macOS/Linux: cp .env.example .env
#    SESSION_SECRET must be random; generate one with:
#    python -c "import secrets; print(secrets.token_urlsafe(48))"
#    MASTER_KEY encrypts sensitive database fields (and uploaded files from M3). Add it with
#    (Windows PowerShell, from the repo root):
#    Add-Content .env ("MASTER_KEY=" + (py -3.11 -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())")) -Encoding utf8
#    Back it up OUTSIDE the repository, for example in a password manager. Without it, everything
#    it encrypted is unreadable (every user would have to set up the authenticator app again).
#    Never commit it, never paste it into a chat or an issue.
#    AUDIT_HEAD_KEY signs the newest audit log entry (D253). Random like SESSION_SECRET, a different one on
#    every computer. Check the log any time, from backend/: uv run python -m app.cli audit-verify

#    Add lines to .env with an editor or Add-Content, not with ">>": in Windows PowerShell 5.1
#    ">>" writes UTF-16, and the settings reader cannot see such a line.

# 2. Local HTTPS certificate (once per computer). mkcert makes a local certificate authority,
#    adds it to this computer's trusted list, and signs a certificate for localhost with it.
winget install FiloSottile.mkcert
mkcert -install                   # asks once to trust the new local authority
mkdir certs
mkcert -cert-file certs/localhost.pem -key-file certs/localhost-key.pem localhost 127.0.0.1 ::1
#    certs/ is never committed (.gitignore and gitleaks). Never share rootCA-key.pem from
#    "mkcert -CAROOT": with it anyone could make certificates this computer trusts.

# 3. Start Postgres, Redis, Mailpit and Caddy (HTTPS)
docker compose up -d
docker compose ps                 # postgres, redis and mailpit say "healthy"; caddy "running"

# 4. Backend
cd backend
uv sync
uv run alembic upgrade head       # create or update the database tables
uv run uvicorn app.main:create_app --factory --reload --no-proxy-headers --no-server-header
# open https://localhost:8443/health  ->  {"status":"ok"}   (through Caddy, HTTPS)
# API docs (development only): https://localhost:8443/docs
# The API listens on 127.0.0.1:8000 only; browsers use https://localhost:8443.

# 4b. Analysis worker (another terminal, from backend/): processes uploaded scans
uv run python -m app.worker
# Without it, uploads stay "queued"; a queued upload is deleted after 1 hour (expired).
# Stop with Ctrl+C. Run one worker: with two, two reports would be written at the same time on the same GPU (D229).
# 2D images (JPG and PNG) are analysed by the real models (D152). Their files are not in
# the repository: set GATE2_MODEL_DIR, CLS4_MODEL_DIR and CLS2D_CROP_MODEL_DIR in .env to the folders that
# hold them, and SEG2D_MODEL_PATH to the outline model's file (examples in .env.example). The worker loads
# them once at start-up (about 40 s); one image then takes about 5 s on a CPU. Without all four every 2D upload fails with "The analysis model is not available on this server".
# 3D studies (T1C + T2) are analysed by the real 3D models: set GATE2_MODEL_DIR, SEG3D_MODEL_DIR and CLS3D_MODEL_DIR (see
# .env.example), and HDBET_MODEL_DIR for scans that still show the skull ("Brain mask for raw 3D scans" below). They load
# at start-up when enough memory is free, otherwise at the first 3D study. On a CPU one study takes 2 to 8 minutes.
# With an NVIDIA graphics card: see "3D models on an NVIDIA graphics card" below.

# 5. Frontend (second terminal)
cd frontend
npm ci
npx next telemetry disable
npm run dev                       # listens on 127.0.0.1:3000 only
# open https://localhost:8443  (Caddy serves the frontend and the API on one address)
# In .env, FRONTEND_ORIGIN must be https://localhost:8443 (email links and Google return there).
# Do not use http://localhost:3000 directly: the session cookies would not reach the API from it.

# 6. Pre-commit checks (once, from the repo root)
backend\.venv\Scripts\pre-commit install     # macOS/Linux: backend/.venv/bin/pre-commit install
```

Test emails arrive in Mailpit: http://localhost:8025

## On a rented server

`deploy/RUNBOOK.md` leads from an empty rented GPU computer to the public website, with backup and restore.

## Brain mask for raw 3D scans

The 3D models learned from scans without a skull. A raw 3D scan (a whole head) therefore first goes through HD-BET, which finds the
brain; everything more than 26 mm away from it is left out, as in the training of the pituitary cases (D239). Scans whose skull is
already removed (BraTS) skip this step and need no HD-BET.

1. Download the model `release_v1.5.0.zip` from https://zenodo.org/records/14445620 (md5 `f97a36f89f8eb3071ff05c6f9ac66b56`).
2. Unpack it into a folder of its own outside the repository, for example `D:\models\hdbet`. The folder must hold `dataset.json`,
   `dataset_fingerprint.json`, `plans.json` and `fold_all\checkpoint_final.pth`.
3. In `.env`: `HDBET_MODEL_DIR=D:\models\hdbet`, then restart the worker. It checks every file's SHA-256 before use.

Without it a raw 3D scan fails with "The analysis model is not available on this server"; nothing is guessed. On the owner's laptop
(CPU) the step takes about 3 minutes.

HD-BET: code Apache-2.0, model files CC BY 4.0. Cite: Isensee F, Schell M, Pflueger I, et al. Automated brain extraction of
multisequence MRI using artificial neural networks. Human Brain Mapping 2019;40:4952-4964. doi:10.1002/hbm.24750.

## 3D models on an NVIDIA graphics card (optional)

A plain `uv sync` installs the CPU version of PyTorch, and that is what CI uses. On a computer with an NVIDIA card, also a rented
server (PowerShell, from `backend/`):

```
uv sync --extra cuda --no-group cpu    # PyTorch with CUDA, a download of a few GB; both options are needed
$env:UV_NO_SYNC="1"                    # in every new terminal, before any "uv run"
uv run python -c "import torch; print(torch.__version__, torch.cuda.is_available())"    # must end in: True
```

Without `UV_NO_SYNC` the next `uv run` quietly puts the CPU version back. On Linux it is `export UV_NO_SYNC=1`. To go back to the
CPU: `uv sync`. The card needs a driver that supports CUDA 13.2 (`nvidia-smi` shows the version); if the last line says False, update it.

| `.env` | Values | Meaning |
|---|---|---|
| `INFERENCE_DEVICE` | `auto` (default), `cpu`, `cuda` | `auto` uses the card when there is one. `cuda` refuses to start the 3D models without one, so a server never falls back to the slow CPU unnoticed |
| `INFERENCE_MIRRORING` | `auto` (default), `on`, `off` | Outline the scan mirrored as well and average: slower, hardly any difference (D241). `auto` = on with a card, off on the CPU |

Every 2D image is first brought into the form the 2D models were trained on (upright, centered, no frame or text; D258). `ROBUST_2D_PREPROCESS=off` in
`.env` turns that off: the models then get the image as uploaded. Restart the worker after changing it. Results: `docs/robust_2d_results.md`.

The report model (Ollama) uses the same card. With less than 12 GB the 3D models and the report model take turns; with more, for example
24 GB, both stay loaded. No other setting is needed.

How long each step takes on a computer: `ml/evaluation/speed/time_steps.py`; the steps are in `docs/gpu_timing.md`.

## Try it: upload a scan and look at the result

Everything from the setup must be running: Docker services, API, **worker** and frontend. After pulling changes, run
`uv run alembic upgrade head` in `backend/` and restart the API and the worker.

Never use scans of real patients. This writes six sample files (a drawn head) to a folder of your choice outside
the repository:

```
cd backend
uv run python -m tests.make_samples "$env:TEMP\neuroscan-samples"
```

1. Open https://localhost:8443, create an account, confirm it from the email in Mailpit (http://localhost:8025) and
   sign in.
2. Choose "New analysis" and upload one of the files: the PNG files as "2D image", the others as "3D study"
   (the file in the table as the T1C, the file with `-t2` in its name as the T2). Then press "Analyse scan": the page shows each step,
   writes the report by itself and opens the result. "View result now" does not wait for the report:

| File | What it shows |
|---|---|
| `head-series.zip` | 3D viewer with letters at the edges: the patient's **left is on the screen's right**. With a tumor it opens at the slice where the outline is largest |
| `head-no-orientation.nii.gz` | The same head without letters. Hemisphere and regions say "Cannot verify", with the reason |
| `head.png` | A 2D image: no letters, no side and no volume |
| `blank.png` | An empty image, which should not be accepted |

3. In the viewer:

| To do this | Use |
|---|---|
| Change the slice (3D) | Wheel, slider, arrow keys; Page Up / Page Down for ten, Home / End for the ends |
| Zoom | + and -, the buttons; the wheel in 2D, Ctrl and the wheel in 3D |
| Brightness and contrast | Drag on the image, or the Window and Level sliders |
| Move the image | "Move" and drag; arrow keys in 2D, Shift and the arrow keys in 3D |
| Back to the start | "Reset view" or 0; "Jump to tumor" for the slice |

4. Choose "Open report" ("Write report" if there is none yet). Each sentence gets a status and, when it names a side, region or volume, what the outline shows.
   "Download PDF" saves the same report.

The trained models analyse these files too, but a drawn head is not an MRI: they may find no tumor or not accept the image, and
the result means nothing medically. All your scans are listed under "History". "Report trail" (for clinicians) shows each step
while an analysis runs, and how the finished report was made. The models and their test results are on the Research page,
which researchers and admins open from the bottom of the sidebar.
Accepted: PNG and JPEG for a 2D image; for a 3D study a DICOM series (its files, folder or a zip) or NIfTI.
DICOM may be uncompressed or compressed as JPEG (baseline or lossless), JPEG-LS or JPEG 2000.

## Sign in with Google (optional)

Without these settings everything else works; `/auth/google/*` answers 404. To turn it on:

1. https://console.cloud.google.com : create a project (free), then "Google Auth Platform".
2. Branding / consent screen: app name NeuroScanAI, your email as support and developer contact.
   Audience: External, publishing status "Testing", and add your own Google account under
   "Test users" (only test users can sign in while it is in testing).
3. Data access: scopes `openid` and `.../auth/userinfo.email` only. Nothing else is needed.
4. Clients: "Create client", type "Web application".
   Authorized redirect URI: `https://localhost:8443/auth/google/callback` (exactly).
   No JavaScript origins are needed: the browser never talks to Google from page scripts.
5. Copy the client ID and secret into `.env` with an editor (never into a chat, issue or commit):
   `GOOGLE_CLIENT_ID=...` and `GOOGLE_CLIENT_SECRET=...`, then restart the API.
6. Try it: on https://localhost:8443/sign-in click "Sign in with Google". Google sends you back to
   the dashboard, to the code step (two-factor on), to "Link your Google account" (an account with
   that email exists: enter its password once) or to "Finish creating your account" (role and consent).

The API endpoints are described in `docs/api.md`.

## Running the checks

Backend tests need the Docker services running. They use a separate database
(`neuroscan_test`, created automatically and rebuilt on every run); your development data is never touched.
In Redis, each test writes only under its own random key prefix and deletes exactly those keys afterwards.
The full backend run takes two to three minutes, mostly real Argon2 password hashing.

```
cd backend
uv run pytest
uv run ruff check .
uv run mypy app tests
$env:RUN_REAL_MODELS="1"; uv run pytest tests/test_real2d_local.py
                                  # the real 2D model files on synthetic pictures (needs the .env folders above);
                                  # skipped otherwise, and in CI, which cannot hold the weights
$env:DEMO_BUNDLE_DIR="<demo bundle>"; uv run pytest tests/test_cgvm_registration.py
                                  # also aligns the real case MEN_00071 (skipped without the folder)

cd frontend
npm test
npm run lint
npm run typecheck
```

Browser tests (Playwright). The first time: `npx playwright install chromium firefox`.

```
cd frontend
npm run build && npm run e2e      # the CI suite: production server on 127.0.0.1:3100, fake API in the tests
npm run screenshots               # design screenshots into docs/screenshots (app running behind Caddy)
$env:E2E_LIVE="1"; npx playwright test e2e/live-auth.spec.ts
                                  # live check against the real API and Mailpit (API, Caddy, frontend running);
                                  # creates a synthetic e2e-<time>@example.com account in the development database
$env:E2E_LIVE="1"; npx playwright test e2e/live-upload.spec.ts
                                  # live uploads (also needs the worker): an 80 MB series, 2D and 3D scans up to the viewer,
                                  # a rejected scan. Creates two accounts; the API allows 10 sign-ups an hour per address
$env:E2E_LIVE="1"; npx playwright test e2e/live-report.spec.ts
                                  # live, from an upload to the PDF (also needs the worker). Creates two accounts
```

The same checks run in GitHub Actions on every push (the browser suite included), plus Semgrep and Gitleaks.

## Stopping the services

```
docker compose down          # stop, keep the data
docker compose down -v       # stop and delete the database data
```
