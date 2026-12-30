# NeuroScanAI — project brief for Claude Code

Read this file, `docs/SECURITY.md` and `docs/DESIGN.md` before doing anything. They are binding.

## What we are building
NeuroScanAI is a final-year project (BSCS, University of Central Punjab, group S26CS005, supervisor Dr. Ghulam Mustafa).
A web app where a clinician uploads a brain MRI (a 3D scan or a single 2D image). The system:
1. checks the upload is a brain MRI (safety gates),
2. classifies the tumor (glioma, meningioma, pituitary, no tumor) with a confidence score,
3. segments (outlines) the tumor,
4. writes a radiology-style report with a LOCAL LLM using RAG,
5. checks every location claim in the report against the segmentation (CGVM) and marks each sentence
   as verified, contradicted, cannot verify, or no claim (labels by kind of claim, D201).

Team: Zukhrof Naveed (ML, Scrum Master), Sana Shahzad (backend, LLM/RAG), Ayesha Tariq (frontend, reports, docs).

## Current state
M0 to M7 are built, and of Phase 3 the real 2D and 3D models, the RAG report with the local LLM, the claim extractor and the real report
check: they run in the app. What is done and what is next: `docs/progress.md`.
The mocks stay behind the same interfaces for the tests; no upload goes to them. The mock writer's fixed sentences are also the
report when the language model is not available.

## Stack (decided)
- Frontend: Next.js (App Router, TypeScript, strict mode), Tailwind CSS, shadcn/ui as a base (restyled per DESIGN.md).
- Backend: FastAPI (Python 3.11), Pydantic v2, SQLAlchemy 2.0 ORM, Alembic migrations.
- Database: PostgreSQL 16. Redis for rate limiting and the job queue.
- Background jobs: inference runs in a worker, never inside the web request.
- Local services via Docker Compose: postgres, redis, mailpit (catches emails in development).
  Ollama (local LLM) is added in Phase 3. The RAG library search ranks a local vectors file by exact cosine
  similarity in numpy instead of ChromaDB (D165): one file instead of a database, no ChromaDB dependencies in the
  backend, exact instead of approximate search, with the same results on the rated test searches.
- PDF: ReportLab.
- Tests: pytest (backend), Vitest + Playwright (frontend).
- CI: GitHub Actions.

## Repository layout
```
neuroscanai/
  CLAUDE.md
  docs/            SECURITY.md, DESIGN.md, API notes, decisions log
  backend/         FastAPI app, models, migrations, workers, tests
  frontend/        Next.js app
  ml/              training and evaluation scripts, result files
  docker-compose.yml
  .github/workflows/
  .env.example     (real .env is never committed)
```

## The facts card (contract between AI and everything else)
Every analysis produces exactly this JSON.
```json
{
  "input_type": "3d_volume | 2d_image",
  "is_brain_mri": true,
  "tumor_present": true,
  "tumor_type": {"label": "glioma", "confidence": 0.93, "uncertain": false},
  "hemisphere": "left | right | bilateral | midline | cannot_verify",
  "regions": ["frontal lobe"],
  "volume_ml": 24.1,
  "mask_file": "masks/<uuid>.nii.gz"
}
```
Rules: for every 2D image (JPG/PNG only since D192), hemisphere is "cannot_verify" and regions is []:
a location claim on one 2D image cannot be verified. volume_ml is null for 2D.
A 2D tumor result has the outline as its mask_file (D185); results from before that have mask_file null (D155), and the page says so.
A 2D image where a tumor is suspected but could not be outlined (D186): tumor_present is true, tumor_type is
{"label": "cannot_determine", "confidence": null, "uncertain": true}, mask_file is null. This label exists for 2D only.
A 2D image where the two checks disagree (no tumor found on the whole image, but an area outlined, D187): the type is given and
"uncertain" is always true. Pages, report and PDF then show "Checks disagree: possible abnormal area. Specialist review required."
instead of the type and its confidence (D191).
A skull-stripped 2D image is rejected without any facts card (D188).
With `ROBUST_2D_PREPROCESS=on` a 2D image is first brought into the form the 2D models were trained on (D258, `docs/2d_input_format.md`). If it does not look like an axial
slice, or no head is found, "uncertain" is always true. The outline (mask_file) lies on the uploaded image all the same.
A 3D file that does not record its orientation (NIfTI with qform and sform codes both 0): hemisphere is
"cannot_verify" and regions is [], because left/right, front/back and up/down would be a guess. volume_ml stays.
A 3D scan that does not already lie on the brain atlas is aligned to it first (D240). Then a side or region is given only if it stays
true within the error of the alignment (about 12 mm); otherwise hemisphere is "cannot_verify" and regions is []. volume_ml stays.
If the outline of such a scan lies near the sella, the sella and the middle of the head are also looked for in the scan itself, with a smaller
error (D242). Where the outline lies decides this, never the tumor type.
A 3D study whose T2 is empty or missing (D184): hemisphere is "cannot_verify" and regions is [], because the outline may be
in the wrong place; "uncertain" is always true. volume_ml stays.
No tumor: tumor_type.label is "no_tumor"; hemisphere, volume_ml and mask_file are null; regions is [].
Not a brain MRI: the scan is rejected; every field after is_brain_mri is null.
Confidence below the UNCERTAIN_THRESHOLD setting (default 0.70) sets "uncertain": true.
The LLM never sees the segmentation mask, only the facts card and retrieved text.
Patient details (name, ID, age, ...) are never on the facts card and no AI step gets them: own encrypted table, added when a report is shown (D207).

## Build order (Phase 2 with mock AI, then Phase 3, then M8)
- M0 Repo setup: folders, Docker Compose, linting, pre-commit, CI, .env.example, README.
- M1 Backend core: DB models + migrations, register, email verification, login, refresh, logout, lockout, password reset.
- M2 Two-factor authentication (authenticator app) and Sign in with Google.
- M3 Upload pipeline: validation, DICOM de-identification, encryption at rest, mock inference worker, facts card.
- M4 Frontend shell: design system, layout, auth pages.
- M5 Upload page and results viewer (2D image + 3D slice viewer with mask overlay).
- M6 Report page with per-sentence verification status (mock), PDF export with disclaimer.
- M7 History, delete my data, export my data, audit log, admin page, Research page (model evaluations), Report trail page.
Then Phase 3: real models, RAG + Ollama report, claim extractor, real CGVM (see docs/progress.md).
- M8 (after Phase 3, so it tests the finished system) Security testing and hardening (see SECURITY.md),
  performance, documentation. The automatic CI checks still run on every commit before that.

## How to work with me (the owner)
I watch in VS Code. Explain in simple words first, then the technical detail.
1. Before each milestone: write a short plan (what files, why) and WAIT for my "go".
2. After EVERY file you create or change, report one line:
   `Changed: <path> — what changed — why (simple words)`
3. After each milestone: run the tests, show results, tell me how to try it myself,
   commit with a clear message, push, then say what comes next.
4. If something fails, say so plainly. Never hide a failing test or skip it silently.
5. If my request has a weak spot, tell me directly before building it.

## Hard rules
- Only work inside this repository. Never touch other folders or my other GitHub repos.
- Never commit secrets. Secrets live in `.env` (git-ignored). Add every new variable to `.env.example` with a dummy value.
- Never type, store or ask for my passwords. I sign in to services myself.
- Ask before: deleting files, force-pushing, rewriting git history, installing system-wide software, dropping database tables.
- No external AI APIs. The LLM is local only (privacy).
- Never put real patient data in the repo, tests or fixtures. Use synthetic data.
- Medical disclaimer on every result and report: "Decision support only. Not a diagnosis. Review by a qualified specialist is required."
- Low-confidence results are labelled "Uncertain — specialist review recommended", never shown as final.
